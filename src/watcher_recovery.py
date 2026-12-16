"""Durable pre-input anchors for delayed CLI transcript attachment.

This journal never stores or resends prompts. While attachment is pending, later
inputs retain the earliest snapshot; files absent from it must start at byte 0.
"""
import json
import hashlib
import logging
import os
import time
from pathlib import Path
from uuid import uuid4

from src import config

FILE = config.STATE_ROOT / '.watcher-recovery.json'
log = logging.getLogger('code-anywhere.watcher-recovery')


def pending() -> dict:
    try:
        return json.loads(FILE.read_text())
    except FileNotFoundError:
        return {}


def _save(data: dict) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    temp = FILE.with_suffix('.tmp')
    # Set private permissions at creation, not after writing the contents.
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as stream:
        json.dump(data, stream, ensure_ascii=False)
        stream.flush()
        os.fsync(stream.fileno())
    temp.replace(FILE)


def input_hash(text: str) -> str:
    return hashlib.sha256(text.strip().encode()).hexdigest()


def expect(cwd: str, backend: str, pane: str, topic_id: int, offsets: dict,
           text_hash: str | None = None) -> dict:
    cwd = str(Path(cwd).resolve())
    data = pending()
    entry = data.get(cwd)
    if not entry or entry['backend'] != backend or entry['topic_id'] != topic_id:
        entry = {'id': uuid4().hex, 'backend': backend, 'topic_id': topic_id,
                 'offsets': {str(Path(p).resolve()): pos for p, pos in offsets.items()},
                 'created_at': time.time()}
    entry['pane'] = pane
    if text_hash:
        entry.setdefault('input_hashes', []).append(text_hash)
    data[cwd] = entry
    _save(data)
    return entry


def get(cwd: str, backend: str, topic_id: int) -> dict | None:
    entry = pending().get(str(Path(cwd).resolve()))
    return entry if entry and entry['backend'] == backend and entry['topic_id'] == topic_id else None


def complete(cwd: str, request_id: str) -> None:
    data = pending()
    key = str(Path(cwd).resolve())
    if (data.get(key) or {}).get('id') == request_id:
        data.pop(key)
        try:
            _save(data)
        except OSError:
            # Attachment already succeeded; retry cleanup without reporting input failure.
            log.warning('Could not clear binding intent; cleanup will retry', exc_info=True)
