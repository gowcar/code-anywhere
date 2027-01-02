"""Durable Thread/session mapping and outbound delivery receipts."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path


def input_id(chat_id: int, topic_id: int, message_id: int) -> str:
    value = f"telegram:{chat_id}:{topic_id}:{message_id}"
    return "msg_ca_" + hashlib.sha256(value.encode()).hexdigest()[:40]


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        path.chmod(0o600)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS threads (
                chat_id INTEGER NOT NULL, topic_id INTEGER NOT NULL,
                session_id TEXT NOT NULL UNIQUE, directory TEXT NOT NULL,
                PRIMARY KEY(chat_id, topic_id)
            );
            CREATE TABLE IF NOT EXISTS archived_topics (
                chat_id INTEGER NOT NULL, topic_id INTEGER NOT NULL, destination TEXT NOT NULL,
                PRIMARY KEY(chat_id,topic_id)
            );
            CREATE TABLE IF NOT EXISTS delivered (
                key TEXT PRIMARY KEY, telegram_id INTEGER
            );
            CREATE TABLE IF NOT EXISTS inputs (
                id TEXT PRIMARY KEY, session_id TEXT NOT NULL,
                payload TEXT NOT NULL, accepted INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS album_messages (
                album_key TEXT NOT NULL, message_id INTEGER NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY(album_key, message_id)
            );
            CREATE TABLE IF NOT EXISTS topic_sync (
                thread_id TEXT PRIMARY KEY, phase TEXT NOT NULL, topic_id INTEGER
            );
            CREATE TABLE IF NOT EXISTS topic_title_pending (topic_id INTEGER PRIMARY KEY);
        """)

    def close(self):
        self.db.close()

    def bind(self, chat_id, topic_id, session_id, directory):
        with self.db:
            self.db.execute("INSERT INTO threads VALUES (?, ?, ?, ?)",
                            (chat_id, topic_id, session_id, str(Path(directory).resolve())))

    def threads(self):
        return [dict(row) for row in self.db.execute("SELECT * FROM threads")]

    def archived_destination(self, chat_id, topic_id):
        row = self.db.execute("SELECT destination FROM archived_topics WHERE chat_id=? AND topic_id=?",
                              (chat_id, topic_id)).fetchone()
        return row[0] if row else None

    def get(self, chat_id, topic_id):
        row = self.db.execute("SELECT * FROM threads WHERE chat_id=? AND topic_id=?",
                              (chat_id, topic_id)).fetchone()
        return dict(row) if row else None

    def topic_job(self, thread_id):
        row = self.db.execute('''SELECT topic_sync.*,
            EXISTS(SELECT 1 FROM topic_title_pending WHERE topic_id=topic_sync.topic_id) AS title_pending
            FROM topic_sync WHERE thread_id=?''', (thread_id,)).fetchone()
        return dict(row) if row else None

    def topic_phase(self, thread_id, phase, topic_id=None, *, title_pending=False):
        with self.db:
            self.db.execute('INSERT INTO topic_sync VALUES (?,?,?) ON CONFLICT(thread_id) DO UPDATE SET phase=excluded.phase,topic_id=COALESCE(excluded.topic_id,topic_sync.topic_id)',
                            (thread_id, phase, topic_id))
            if title_pending:
                self.db.execute('INSERT OR IGNORE INTO topic_title_pending VALUES (?)', (topic_id,))

    def finish_topic_title(self, topic_id):
        with self.db:
            self.db.execute('DELETE FROM topic_title_pending WHERE topic_id=?', (topic_id,))

    def sent(self, key):
        return self.db.execute("SELECT 1 FROM delivered WHERE key=?", (key,)).fetchone() is not None

    def mark(self, key, telegram_id=None):
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO delivered VALUES (?, ?)", (key, telegram_id))

    def enqueue(self, message_id, session_id, payload):
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO inputs VALUES (?, ?, ?, 0)",
                            (message_id, session_id, json.dumps(payload)))

    def pending(self):
        return [dict(row) for row in self.db.execute("SELECT * FROM inputs WHERE accepted=0")]

    def accept(self, message_id):
        with self.db:
            self.db.execute("UPDATE inputs SET accepted=1 WHERE id=?", (message_id,))

    def is_own_input(self, message_id):
        return self.db.execute("SELECT 1 FROM inputs WHERE id=?", (message_id,)).fetchone() is not None

    def input_status(self, message_id):
        row = self.db.execute("SELECT accepted FROM inputs WHERE id=?", (message_id,)).fetchone()
        return row[0] if row else None

    def add_album_message(self, album_key, message):
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO album_messages VALUES (?, ?, ?)",
                            (album_key, message["message_id"], json.dumps(message)))

    def albums(self):
        groups = {}
        for row in self.db.execute("SELECT * FROM album_messages ORDER BY message_id"):
            groups.setdefault(row["album_key"], []).append(json.loads(row["payload"]))
        return groups

    def remove_album(self, key):
        with self.db:
            self.db.execute("DELETE FROM album_messages WHERE album_key=?", (key,))
