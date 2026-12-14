"""Persistent at-least-once delivery journal shared by Gateway and workers."""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path


class UpdateDeduplicator:
    """Atomically lease and complete update IDs using a tiny SQLite journal.

    A claim starts as ``pending`` and becomes durable only after ``complete``.
    If a process dies before acknowledgement, the lease expires and the update
    can be delivered again instead of being lost.
    """

    def __init__(self, path: str | Path, *, keep: int = 10_000) -> None:
        if keep < 1:
            raise ValueError("keep must be positive")
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.keep = keep
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS processed_updates ("
            "update_id INTEGER PRIMARY KEY, status TEXT NOT NULL, claimed_at REAL NOT NULL)"
        )
        self._db.commit()

    def claim(self, update_id: int, *, lease_seconds: float = 30.0) -> bool:
        if not isinstance(update_id, int) or isinstance(update_id, bool):
            raise TypeError("update_id must be an integer")
        if lease_seconds < 0:
            raise ValueError("lease_seconds cannot be negative")
        with self._lock:
            now = time.time()
            cursor = self._db.execute(
                "INSERT OR IGNORE INTO processed_updates(update_id, status, claimed_at) "
                "VALUES (?, 'pending', ?)",
                (update_id, now),
            )
            claimed = cursor.rowcount == 1
            if not claimed:
                cursor = self._db.execute(
                    "UPDATE processed_updates SET claimed_at = ? "
                    "WHERE update_id = ? AND status = 'pending' AND claimed_at <= ?",
                    (now, update_id, now - lease_seconds),
                )
                claimed = cursor.rowcount == 1
            self._db.commit()
            return claimed

    def status(self, update_id: int) -> str | None:
        """Return ``pending``/``complete`` for an existing update journal row."""
        with self._lock:
            row = self._db.execute(
                "SELECT status FROM processed_updates WHERE update_id = ?",
                (update_id,),
            ).fetchone()
        return row[0] if row else None

    def complete(self, update_id: int) -> None:
        """Mark a claimed update complete after its consumer accepts it."""
        with self._lock:
            cursor = self._db.execute(
                "UPDATE processed_updates SET status = 'complete' "
                "WHERE update_id = ? AND status = 'pending'",
                (update_id,),
            )
            if cursor.rowcount != 1:
                self._db.rollback()
                raise KeyError(f"update {update_id} is not pending")
            self._trim()
            self._db.commit()

    def release(self, update_id: int) -> None:
        """Release a pending update immediately after a known delivery failure."""
        with self._lock:
            self._db.execute(
                "DELETE FROM processed_updates WHERE update_id = ? AND status = 'pending'",
                (update_id,),
            )
            self._db.commit()

    def _trim(self) -> None:
        self._db.execute(
            "DELETE FROM processed_updates WHERE status = 'complete' AND update_id NOT IN ("
            "SELECT update_id FROM processed_updates WHERE status = 'complete' "
            "ORDER BY update_id DESC LIMIT ?)",
            (self.keep,),
        )

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def __enter__(self) -> "UpdateDeduplicator":
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()
