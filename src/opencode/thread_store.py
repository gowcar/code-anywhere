"""Persistent logical conversations, generations and idempotent input delivery."""
from __future__ import annotations

import json
import base64
from pathlib import Path
import sqlite3
import time
import uuid

SEQUENCE_STRIDE = 1_000_000_000


def conversation_url(origin, canonical_sid):
    """Use a native route: installed native service workers intercept SPA aliases."""
    origin = origin.rstrip('/')
    encoded = base64.urlsafe_b64encode(origin.encode()).decode().rstrip('=')
    return f'{origin}/server/{encoded}/session/{canonical_sid}'


class ThreadStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        path.chmod(0o600)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA foreign_keys=ON;
            CREATE TABLE IF NOT EXISTS logical_threads (
                id TEXT PRIMARY KEY, canonical_sid TEXT UNIQUE NOT NULL,
                active_sid TEXT UNIQUE NOT NULL, directory TEXT NOT NULL,
                title TEXT NOT NULL, brain TEXT NOT NULL, created REAL NOT NULL,
                rotate_after INTEGER NOT NULL DEFAULT 3, compactions INTEGER NOT NULL DEFAULT 0,
                retry_at REAL NOT NULL DEFAULT 0, failures INTEGER NOT NULL DEFAULT 0,
                settings_revision INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS thread_generations (
                sid TEXT PRIMARY KEY, thread_id TEXT NOT NULL REFERENCES logical_threads(id),
                generation INTEGER NOT NULL, state TEXT NOT NULL,
                UNIQUE(thread_id,generation)
            );
            CREATE TABLE IF NOT EXISTS thread_rotations (
                id TEXT PRIMARY KEY, thread_id TEXT NOT NULL REFERENCES logical_threads(id),
                old_sid TEXT NOT NULL, new_sid TEXT UNIQUE NOT NULL,
                phase TEXT NOT NULL, data TEXT NOT NULL, error TEXT,
                retry_at REAL NOT NULL DEFAULT 0, created REAL NOT NULL
            );
            CREATE UNIQUE INDEX IF NOT EXISTS thread_one_rotation
                ON thread_rotations(thread_id) WHERE phase NOT IN ('done','cancelled');
            CREATE TABLE IF NOT EXISTS thread_inputs (
                id TEXT PRIMARY KEY, thread_id TEXT NOT NULL REFERENCES logical_threads(id),
                payload TEXT NOT NULL, native_sid TEXT, state TEXT NOT NULL DEFAULT 'pending',
                created REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS thread_compactions (
                sid TEXT NOT NULL, message_id TEXT NOT NULL, PRIMARY KEY(sid,message_id)
            );
            CREATE TABLE IF NOT EXISTS thread_hidden_messages (id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS thread_message_owners (id TEXT PRIMARY KEY, sid TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS thread_retired (thread_id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS thread_settings (
                thread_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
                revision INTEGER NOT NULL, PRIMARY KEY(thread_id,key)
            );
        """)

    def close(self):
        self.db.close()

    def all(self):
        return [dict(r) for r in self.db.execute('''SELECT * FROM logical_threads
            WHERE id NOT IN (SELECT thread_id FROM thread_retired) ORDER BY created''')]

    def retire(self, thread_id):
        """Stop automation for an explicitly cleaned test Thread; keep history."""
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO thread_retired VALUES (?)', (thread_id,))
            self.db.execute("UPDATE thread_inputs SET state='cancelled' WHERE thread_id=? AND state='pending'", (thread_id,))
            self.db.execute("UPDATE thread_rotations SET phase='cancelled' WHERE thread_id=? AND phase NOT IN ('done','cancelled')", (thread_id,))

    def by_id(self, thread_id):
        row = self.db.execute('SELECT * FROM logical_threads WHERE id=?', (thread_id,)).fetchone()
        return dict(row) if row else None

    def resolve(self, sid):
        row = self.db.execute('''SELECT t.* FROM logical_threads t
            JOIN thread_generations g ON g.thread_id=t.id WHERE g.sid=?''', (sid,)).fetchone()
        return dict(row) if row else None

    def register(self, info, brain, *, rotate_after=3):
        if info.get('parentID'):
            raise ValueError('Only root sessions can become a logical thread')
        if found := self.resolve(info['id']):
            return found
        tid = 'thr_' + uuid.uuid4().hex
        with self.db:
            self.db.execute('''INSERT INTO logical_threads
                (id,canonical_sid,active_sid,directory,title,brain,created,rotate_after)
                VALUES (?,?,?,?,?,?,?,?)''',
                (tid, info['id'], info['id'], info['location']['directory'], info.get('title') or 'New session',
                 json.dumps(brain), info.get('time', {}).get('created', time.time() * 1000), rotate_after))
            self.db.execute('INSERT INTO thread_generations VALUES (?,?,0,?)', (info['id'], tid, 'active'))
        return self.by_id(tid)

    def generations(self, thread_id):
        return [dict(r) for r in self.db.execute(
            'SELECT * FROM thread_generations WHERE thread_id=? ORDER BY generation', (thread_id,))]

    def generation(self, sid):
        row = self.db.execute('SELECT * FROM thread_generations WHERE sid=?', (sid,)).fetchone()
        return dict(row) if row else None

    def rotation(self, thread_id):
        row = self.db.execute("SELECT * FROM thread_rotations WHERE thread_id=? AND phase NOT IN ('done','cancelled')",
                              (thread_id,)).fetchone()
        return dict(row) if row else None

    def request_rotation(self, thread_id):
        if current := self.rotation(thread_id):
            return current
        thread = self.by_id(thread_id)
        rid = uuid.uuid4().hex
        with self.db:
            self.db.execute('''INSERT INTO thread_rotations
                (id,thread_id,old_sid,new_sid,phase,data,created) VALUES (?,?,?,?,?,?,?)''',
                (rid, thread_id, thread['active_sid'], 'ses_ca_' + rid, 'pending', '{}', time.time()))
        return self.rotation(thread_id)

    def phase(self, rid, phase, *, data=None, error=None, retry_at=0):
        with self.db:
            if data is not None:
                self.db.execute('UPDATE thread_rotations SET data=? WHERE id=?', (json.dumps(data), rid))
            self.db.execute('UPDATE thread_rotations SET phase=?,error=?,retry_at=? WHERE id=?',
                            (phase, error, retry_at, rid))

    def preparing(self, rotation):
        with self.db:
            generation = self.db.execute('SELECT MAX(generation)+1 FROM thread_generations WHERE thread_id=?',
                                         (rotation['thread_id'],)).fetchone()[0]
            self.db.execute('INSERT OR IGNORE INTO thread_generations VALUES (?,?,?,?)',
                            (rotation['new_sid'], rotation['thread_id'], generation, 'preparing'))

    def cutover(self, rotation, *, settings_revision=None):
        """One transaction changes the pointer and its generation states."""
        with self.db:
            if settings_revision is not None and self.by_id(rotation['thread_id'])['settings_revision'] != settings_revision:
                return False
            changed = self.db.execute('''UPDATE logical_threads SET active_sid=?,compactions=0,failures=0,retry_at=0
                WHERE id=? AND active_sid=?''',
                (rotation['new_sid'], rotation['thread_id'], rotation['old_sid'])).rowcount
            if not changed:
                if self.by_id(rotation['thread_id'])['active_sid'] != rotation['new_sid']:
                    raise RuntimeError('Concurrent thread cutover')
                return True
            self.db.execute("UPDATE thread_generations SET state='archived' WHERE sid=?", (rotation['old_sid'],))
            self.db.execute("UPDATE thread_generations SET state='active' WHERE sid=?", (rotation['new_sid'],))
            self.db.execute("UPDATE thread_rotations SET phase='cleanup',error=NULL,retry_at=0 WHERE id=?", (rotation['id'],))
            if settings_revision is not None:
                self.db.execute('DELETE FROM thread_settings WHERE thread_id=? AND revision<=?',
                                (rotation['thread_id'], settings_revision))
            return True

    def observe_compactions(self, sid, ids, *, baseline=False):
        thread = self.resolve(sid)
        if not thread or thread['active_sid'] != sid:
            return
        with self.db:
            count = 0
            for mid in ids:
                count += self.db.execute('INSERT OR IGNORE INTO thread_compactions VALUES (?,?)', (sid, mid)).rowcount
            if not baseline:
                self.db.execute('UPDATE logical_threads SET compactions=compactions+? WHERE id=?', (count, thread['id']))

    def enqueue(self, thread, payload):
        mid = payload.setdefault('id', 'msg_ca_' + uuid.uuid4().hex)
        encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO thread_inputs (id,thread_id,payload,created) VALUES (?,?,?,?)',
                            (mid, thread['id'], encoded, time.time() * 1000))
            row = dict(self.db.execute('SELECT * FROM thread_inputs WHERE id=?', (mid,)).fetchone())
            if row['thread_id'] != thread['id'] or row['payload'] != encoded:
                raise ValueError('Message ID was already used for different input')
        return row

    def inputs(self, thread_id):
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM thread_inputs WHERE thread_id=? AND state='pending' ORDER BY created,rowid", (thread_id,))]

    def input_watermark(self, thread_id):
        return self.db.execute('SELECT COALESCE(MAX(rowid),0) FROM thread_inputs WHERE thread_id=?',
                               (thread_id,)).fetchone()[0]

    def user_input_after(self, thread_id, watermark):
        return self.db.execute('''SELECT 1 FROM thread_inputs i WHERE thread_id=? AND rowid>?
            AND NOT EXISTS (SELECT 1 FROM thread_hidden_messages h WHERE h.id=i.id) LIMIT 1''',
                               (thread_id, watermark)).fetchone() is not None

    def target(self, mid, sid):
        with self.db:
            self.db.execute('UPDATE thread_inputs SET native_sid=COALESCE(native_sid,?) WHERE id=?', (sid, mid))
            return self.db.execute('SELECT native_sid FROM thread_inputs WHERE id=?', (mid,)).fetchone()[0]

    def delivered(self, mid):
        with self.db:
            self.db.execute("UPDATE thread_inputs SET state='delivered' WHERE id=?", (mid,))

    def cancel_input(self, mid, thread_id):
        with self.db:
            return self.db.execute("UPDATE thread_inputs SET state='cancelled' WHERE id=? AND thread_id=? AND native_sid IS NULL AND state='pending'",
                                   (mid, thread_id)).rowcount > 0

    def cancel_inputs(self, thread_id):
        with self.db:
            rows = self.inputs(thread_id)
            self.db.execute("UPDATE thread_inputs SET state='cancelled' WHERE thread_id=? AND state='pending'", (thread_id,))
            self.db.execute('UPDATE logical_threads SET compactions=0 WHERE id=?', (thread_id,))
            return rows

    def hide(self, *ids):
        with self.db:
            self.db.executemany('INSERT OR IGNORE INTO thread_hidden_messages VALUES (?)', [(mid,) for mid in ids])

    def hidden(self, mid):
        return self.db.execute('SELECT 1 FROM thread_hidden_messages WHERE id=?', (mid,)).fetchone() is not None

    def remember_messages(self, sid, messages):
        with self.db:
            self.db.executemany('INSERT OR IGNORE INTO thread_message_owners VALUES (?,?)', [(m['id'], sid) for m in messages])

    def owner(self, mid):
        row = self.db.execute('SELECT sid FROM thread_message_owners WHERE id=?', (mid,)).fetchone()
        return row[0] if row else None

    def rename(self, thread_id, title):
        with self.db:
            self.db.execute('UPDATE logical_threads SET title=? WHERE id=?', (title, thread_id))

    def failed(self, rotation, reason):
        with self.db:
            self.db.execute("UPDATE thread_rotations SET phase='cancelled',error=? WHERE id=?", (reason, rotation['id']))
            self.db.execute("UPDATE thread_generations SET state='abandoned' WHERE sid=?", (rotation['new_sid'],))
            failures = self.by_id(rotation['thread_id'])['failures'] + 1
            self.db.execute('UPDATE logical_threads SET failures=?,retry_at=? WHERE id=?',
                            (failures, time.time() + min(900, 30 * 2 ** min(failures, 5)), rotation['thread_id']))

    def set_settings(self, thread_id, values):
        with self.db:
            self.db.execute('UPDATE logical_threads SET settings_revision=settings_revision+1 WHERE id=?', (thread_id,))
            revision = self.by_id(thread_id)['settings_revision']
            for key, value in values.items():
                self.db.execute('INSERT OR REPLACE INTO thread_settings VALUES (?,?,?,?)',
                                (thread_id, key, json.dumps(value), revision))
            if 'title' in values:
                self.db.execute('UPDATE logical_threads SET title=? WHERE id=?', (values['title'], thread_id))

    def settings(self, thread_id):
        return {r['key']: json.loads(r['value']) for r in self.db.execute(
            'SELECT key,value FROM thread_settings WHERE thread_id=?', (thread_id,))}

    def settings_applied(self, thread_id, revision):
        with self.db:
            self.db.execute('DELETE FROM thread_settings WHERE thread_id=? AND revision<=?', (thread_id, revision))


def project_identity(value, store: ThreadStore):
    """Rewrite protocol identity fields, never arbitrary text/tool/file contents."""
    if isinstance(value, list):
        return [project_identity(v, store) for v in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        target = store.resolve(key) if key.startswith('ses_') else None
        output_key = target['canonical_sid'] if target else key
        if key in {'id', 'sessionID', 'parentID', 'aggregateID'} and isinstance(item, str) and item.startswith('ses_'):
            thread = store.resolve(item)
            result[output_key] = thread['canonical_sid'] if thread else item
        elif key in {'text', 'summary', 'input', 'output', 'metadata', 'content'}:
            # Content can contain tool payloads whose incidental "id" is not a session identity.
            result[output_key] = item
        else:
            result[output_key] = project_identity(item, store)
    if isinstance(value.get('aggregateID'), str) and isinstance(value.get('seq'), int):
        if generation := store.generation(value['aggregateID']):
            result['seq'] = generation['generation'] * SEQUENCE_STRIDE + value['seq']
    return result
