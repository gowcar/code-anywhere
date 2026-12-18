"""Durable Telegram input receipts for the tmux bridge."""
import json
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

from src.config import STATE_ROOT
from src.watcher_recovery import input_hash

DB = STATE_ROOT / ".cli-delivery.sqlite3"
RETENTION = 7 * 24 * 3600
BINDING_WAIT = 180


@contextmanager
def _db():
    fd = os.open(DB, os.O_CREAT | os.O_WRONLY, 0o600)
    os.close(fd)
    with closing(sqlite3.connect(DB)) as conn, conn:
        conn.row_factory = sqlite3.Row
        conn.execute('''CREATE TABLE IF NOT EXISTS inputs (
            chat INTEGER, message INTEGER, topic INTEGER, cwd TEXT, pane TEXT, backend TEXT,
            digest TEXT, offsets TEXT, created REAL, state TEXT, path TEXT, position INTEGER,
            PRIMARY KEY(chat, message), UNIQUE(path, position))''')
        yield conn


def reserve(chat, message, topic, cwd, pane, backend, text, offsets):
    from src.api_server import unwrap_pasted
    with _db() as conn:
        now = time.time()
        conn.execute('DELETE FROM inputs WHERE created < ?', (now - RETENTION,))
        return bool(conn.execute('INSERT OR IGNORE INTO inputs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL)',
            (chat, message, topic, str(Path(cwd).resolve()), pane, backend, input_hash(unwrap_pasted(text)),
             json.dumps(offsets), now, 'prepared')).rowcount)


def advance(chat, message, state):
    with _db() as conn:
        prior = 'sending' if state == 'submitted' else 'prepared'
        conn.execute('UPDATE inputs SET state = ? WHERE chat = ? AND message = ? AND state = ?',
                     (state, chat, message, prior))


def latest(chat, topic, message=None):
    if not DB.exists():
        return None
    with _db() as conn:
        source = conn.execute('SELECT * FROM inputs WHERE chat = ? AND topic = ? ORDER BY created DESC LIMIT 1',
                              (chat, topic)) if message is None else conn.execute(
            'SELECT * FROM inputs WHERE chat = ? AND topic = ? AND message = ?', (chat, topic, message))
        return source.fetchone()


def awaiting_receipt(cwd, topic):
    if not DB.exists():
        return False
    with _db() as conn:
        return conn.execute("""SELECT 1 FROM inputs WHERE cwd = ? AND topic = ? AND created >= ?
                               AND state IN ('sending', 'submitted') LIMIT 1""",
                            (str(Path(cwd).resolve()), topic, time.time() - BINDING_WAIT)).fetchone() is not None


def claude_successor(cwd, topic, current, folder):
    """Recover a missed SessionStart only from a unique log with the full input."""
    if folder is None or not DB.exists():
        return None
    from src.agent_sessions import public_text, tail_events
    from src.api_server import unwrap_pasted

    with _db() as conn:
        recent = conn.execute("""SELECT digest, offsets FROM inputs WHERE cwd = ? AND topic = ? AND backend = 'claude'
                                AND created >= ? AND state IN ('sending', 'submitted')""",
                              (str(Path(cwd).resolve()), topic, time.time() - BINDING_WAIT)).fetchall()
    if not recent:
        return None
    candidates = []
    for path in folder.glob('*.jsonl'):
        try:
            size = path.stat().st_size
        except FileNotFoundError:
            continue
        if path == current or not size:
            continue
        starts = [(row['digest'], json.loads(row['offsets']).get(str(path.resolve()), 0)) for row in recent]
        for digest, offset in starts:
            if offset >= size:
                continue
            events = tail_events(path, offset, limit=2 << 20)
            for event in events:
                if event.get('isMeta') or event.get('isCompactSummary'):
                    continue
                role, text = public_text(event)
                if role == 'user' and input_hash(unwrap_pasted(text)) == digest:
                    break
            else:
                continue
            if path not in candidates:
                candidates.append(path)
            break
    return candidates[0] if len(candidates) == 1 else None


def accept(chat, topic, cwd, backend, path, event_start, text):
    """Bind one native user event to one input, including after Worker recovery."""
    if not DB.exists():
        return None
    path = str(Path(path).resolve())
    cwd = str(Path(cwd).resolve())
    digest = input_hash(text)
    with _db() as conn:
        prior = conn.execute('SELECT message FROM inputs WHERE path = ? AND position = ? AND chat = ? AND topic = ?',
                             (path, event_start, chat, topic)).fetchone()
        if prior:
            return prior['message']
        for row in conn.execute('''SELECT message, offsets FROM inputs
                WHERE chat = ? AND topic = ? AND cwd = ? AND backend = ? AND digest = ?
                  AND state IN ('sending', 'submitted')
                ORDER BY created, message''', (chat, topic, cwd, backend, digest)):
            if event_start >= json.loads(row['offsets']).get(path, 0):
                conn.execute("UPDATE inputs SET state = 'accepted', path = ?, position = ? WHERE chat = ? AND message = ?",
                             (path, event_start, chat, row['message']))
                return row['message']
        return None
