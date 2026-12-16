"""Durable pre-input cursors for CLI rollouts which do not exist yet.

This journal only recovers output subscriptions. It never injects or retries a
user command. A pane's actual CLI process identity must still match on recovery.
"""
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import time
import uuid

from src import config

DB_FILE = config.STATE_ROOT / '.cli-bindings.sqlite3'


@contextmanager
def connection():
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_FILE)
    DB_FILE.chmod(0o600)
    db.row_factory = sqlite3.Row
    db.execute('''CREATE TABLE IF NOT EXISTS bindings (
        pane TEXT PRIMARY KEY, id TEXT NOT NULL, cwd TEXT NOT NULL,
        pid TEXT NOT NULL, started TEXT NOT NULL, offsets TEXT NOT NULL,
        excluded_sid TEXT, sid TEXT, path TEXT, cursor INTEGER,
        state TEXT NOT NULL, created REAL NOT NULL)''')
    try:
        with db:
            yield db
    finally:
        db.close()


def get(pane, cwd=None):
    if not DB_FILE.exists():
        return None
    with connection() as db:
        row = db.execute("SELECT * FROM bindings WHERE pane=? AND state IN ('pending','watching')", (pane,)).fetchone()
        if row is None or cwd is not None and row['cwd'] != str(Path(cwd).resolve()):
            return None
        return {**dict(row), 'offsets': json.loads(row['offsets'])}


def pending():
    if not DB_FILE.exists():
        return []
    with connection() as db:
        return [dict(r) for r in db.execute("SELECT * FROM bindings WHERE state='pending'")]


def prepare(pane, cwd, pid, started, offsets, excluded_sid=None):
    cwd = str(Path(cwd).resolve())
    previous = get(pane, cwd)
    # A second input may arrive while the first rollout is still being created.
    # Preserve the earliest snapshot, including the absence of a new file.
    if (previous and previous['pid'] == pid and previous['started'] == started
            and excluded_sid is None):
        return previous['id']
    if previous and previous['excluded_sid'] == excluded_sid and previous['state'] == 'pending':
        return previous['id']
    ident = uuid.uuid4().hex
    with connection() as db:
        db.execute('INSERT OR REPLACE INTO bindings VALUES (?,?,?,?,?,?,?,NULL,NULL,NULL,?,?)',
                   (pane, ident, cwd, pid, started, json.dumps(offsets), excluded_sid, 'pending', time.time()))
    return ident


def bind(ident, sid, path, cursor):
    with connection() as db:
        return db.execute("UPDATE bindings SET state='watching',sid=?,path=?,cursor=? WHERE id=?",
                          (sid, str(Path(path).resolve()), cursor, ident)).rowcount == 1


def finish(ident):
    with connection() as db:
        db.execute("UPDATE bindings SET state='done' WHERE id=?", (ident,))


def checkpoint(path, cursor, *, complete=False):
    if not DB_FILE.exists():
        return
    with connection() as db:
        db.execute("UPDATE bindings SET cursor=MAX(cursor,?),state=? WHERE path=? AND state='watching'",
                   (cursor, 'done' if complete else 'watching', str(Path(path).resolve())))


def cursor_for(row, path, file_size):
    key = str(Path(path).resolve())
    cursor = row['cursor'] if row['path'] == key and row['cursor'] is not None else row['offsets'].get(key, 0)
    if cursor > file_size:
        raise ValueError('Pending CLI rollout was truncated; refusing to replay from another position')
    return cursor
