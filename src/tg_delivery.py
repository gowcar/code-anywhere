"""Durable Telegram-to-terminal outbox and native transcript receipts.

tmux confirms keystrokes, not that a CLI accepted a turn. Every user message has
a stable marker; only a native user event carrying that marker completes it.
"""

from contextlib import contextmanager
from datetime import datetime, timedelta
import hashlib
import json
import mmap
import os
from pathlib import Path
import sqlite3
import time


DB_PATH = Path.home() / ".local" / "share" / "code-anywhere" / "tg-delivery.sqlite3"
MARKER_PREFIX = "[code-anywhere delivery "


def delivery_id(chat_id: int, message_id: int) -> str:
    return f"tg:{chat_id}:{message_id}"


def marker(key: str) -> str:
    return f"{MARKER_PREFIX}{key}]"


def payload(text: str, key: str) -> str:
    return f"{text}\n\n{marker(key)}"


@contextmanager
def _db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=5)
    DB_PATH.chmod(0o600)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS deliveries (
        id TEXT PRIMARY KEY, chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
        topic_id INTEGER, cwd TEXT NOT NULL, text TEXT,
        fingerprint TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
        created REAL NOT NULL, next_retry REAL NOT NULL, notified INTEGER NOT NULL DEFAULT 0
    )""")
    try:
        with db:
            yield db
    finally:
        db.close()


def remember(chat_id: int, message_id: int, topic_id: int | None, cwd: str, text: str) -> dict:
    key = delivery_id(chat_id, message_id)
    fingerprint = hashlib.sha256(text.encode()).hexdigest()
    now = time.time()
    with _db() as db:
        db.execute("INSERT OR IGNORE INTO deliveries "
                   "(id,chat_id,message_id,topic_id,cwd,text,fingerprint,status,created,next_retry) "
                   "VALUES (?,?,?,?,?,?,?,'pending',?,?)",
                   (key, chat_id, message_id, topic_id, cwd, text, fingerprint, now, now))
        row = dict(db.execute("SELECT * FROM deliveries WHERE id=?", (key,)).fetchone())
    if row["fingerprint"] != fingerprint or row["cwd"] != cwd:
        raise ValueError("Telegram delivery ID reused with different content or project")
    return row


def get(key: str) -> dict | None:
    with _db() as db:
        row = db.execute("SELECT * FROM deliveries WHERE id=?", (key,)).fetchone()
    return dict(row) if row else None


def due(limit: int = 20) -> list[dict]:
    with _db() as db:
        rows = db.execute("SELECT * FROM deliveries WHERE status='pending' AND next_retry<=? "
                          "ORDER BY created LIMIT ?", (time.time(), limit)).fetchall()
    return [dict(row) for row in rows]


def has_prior_pending(chat_id: int, topic_id: int | None, key: str, created: float) -> bool:
    """Keep one Telegram conversation in order until the earlier message is signed."""
    with _db() as db:
        row = db.execute("SELECT 1 FROM deliveries WHERE chat_id=? AND topic_id IS ? AND status='pending' "
                         "AND (created<? OR (created=? AND id<?)) LIMIT 1",
                         (chat_id, topic_id, created, created, key)).fetchone()
    return bool(row)


def attempted(key: str, pause: float = 20) -> int | None:
    with _db() as db:
        updated = db.execute("UPDATE deliveries SET attempts=attempts+1,next_retry=? "
                             "WHERE id=? AND status='pending'", (time.time() + pause, key))
        if not updated.rowcount:
            return None
        row = db.execute("SELECT attempts FROM deliveries WHERE id=?", (key,)).fetchone()
    return row[0]


def defer(key: str, pause: float) -> None:
    with _db() as db:
        db.execute("UPDATE deliveries SET next_retry=? WHERE id=? AND status='pending'",
                   (time.time() + pause, key))


def received(key: str) -> None:
    with _db() as db:
        db.execute("UPDATE deliveries SET status='received',text=NULL,next_retry=0 "
                   "WHERE id=?", (key,))


def notified(key: str) -> bool:
    with _db() as db:
        updated = db.execute("UPDATE deliveries SET notified=1 "
                             "WHERE id=? AND status='pending' AND notified=0", (key,))
    return bool(updated.rowcount)


def notification_failed(key: str) -> None:
    with _db() as db:
        db.execute("UPDATE deliveries SET notified=0 WHERE id=? AND status='pending'", (key,))


def _candidate_codex_paths(cwd: str, since: float) -> list[Path]:
    home = Path(os.getenv("CODEX_HOME", str(Path.home() / ".codex")))
    paths: set[Path] = set()
    state = home / "state_5.sqlite"
    if state.is_file():
        try:
            db = sqlite3.connect(f"file:{state}?mode=ro", uri=True, timeout=1)
            try:
                rows = db.execute("SELECT rollout_path FROM threads WHERE cwd IN (?,?)",
                                  (cwd, str(Path(cwd).resolve()))).fetchall()
            finally:
                db.close()
            paths.update(Path(row[0]) for row in rows if row[0])
        except sqlite3.Error:
            pass
    now = datetime.now()
    days = {datetime.fromtimestamp(since).date(), now.date(), (now - timedelta(days=1)).date()}
    for day in days:
        folder = home / "sessions" / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}"
        paths.update(folder.glob("rollout-*.jsonl"))
    return [path for path in paths if _mtime(path) >= since - 5]


def _candidate_claude_paths(cwd: str, since: float) -> list[Path]:
    from src import projects
    folder = projects.claude_dir(cwd)
    return [path for path in folder.glob("*.jsonl") if _mtime(path) >= since - 5] if folder else []


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0


def _valid_codex_rollout(path: Path, cwd: str) -> bool:
    try:
        with path.open() as handle:
            meta = json.loads(handle.readline())
        payload = meta.get("payload", {})
        return (meta.get("type") == "session_meta" and payload.get("cwd")
                and Path(payload["cwd"]).resolve() == Path(cwd).resolve()
                and not isinstance(payload.get("source"), dict))
    except (OSError, ValueError, TypeError):
        return False


def _contains_native_user(path: Path, wanted: str) -> bool:
    """Search only matching JSONL records, even when a resumed rollout is large."""
    from src.agent_sessions import public_text
    needle = wanted.encode()
    try:
        with path.open("rb") as handle:
            if not path.stat().st_size:
                return False
            with mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
                pos = data.find(needle)
                while pos >= 0:
                    start = data.rfind(b"\n", 0, pos) + 1
                    end = data.find(b"\n", pos)
                    if end < 0:
                        break  # incomplete JSONL record
                    try:
                        event = json.loads(data[start:end])
                        if event.get("type") == "attachment":
                            attachment = event.get("attachment") or {}
                            if attachment.get("type") == "queued_command" and wanted in json.dumps(attachment):
                                return True
                        role, body = public_text(event)
                        if role == "user" and wanted in body:
                            return True
                    except (ValueError, UnicodeError):
                        pass
                    pos = data.find(needle, end + 1)
    except (OSError, ValueError):
        pass
    return False


def native_receipt(cwd: str, backend: str, key: str, since: float) -> str | None:
    candidates = (_candidate_codex_paths(cwd, since) if backend == "codex"
                  else _candidate_claude_paths(cwd, since))
    for path in sorted(candidates, key=_mtime, reverse=True):
        if backend == "codex" and not _valid_codex_rollout(path, cwd):
            continue
        if _contains_native_user(path, marker(key)):
            return str(path)
    return None
