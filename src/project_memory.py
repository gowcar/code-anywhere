"""Project-owned, evidence-backed memories; no transcript or private shadow database."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import uuid

KINDS = {'constraint', 'decision', 'lesson', 'fact'}
STATES = {'candidate', 'active', 'retired'}
RELATIVE_PATH = 'recon/wiki/MEMORY.json'
MAX_BYTES = 256 * 1024
ENTRY_ID = re.compile(r'mem_[a-f0-9]{12}\Z')


class MemoryConflict(ValueError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def checked_text(value, name, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or '\x00' in value:
        raise ValueError(f'{name} 必须填写，且最多 {limit} 字。')
    return value.strip()


def validate_entry(entry):
    for key, limit in [('title', 100), ('trigger', 1000), ('action', 3000), ('verification', 1500)]:
        entry[key] = checked_text(entry.get(key), key, limit)
    if entry.get('kind') not in KINDS or entry.get('state') not in STATES:
        raise ValueError('记忆类型或状态无效。')
    if not isinstance(entry.get('evidence'), list) or not 1 <= len(entry['evidence']) <= 10:
        raise ValueError('记忆必须附 1 到 10 条来源或验证证据。')
    entry['evidence'] = [checked_text(v, 'evidence', 1000) for v in entry['evidence']]
    if not isinstance(entry.get('tags'), list) or len(entry['tags']) > 10:
        raise ValueError('最多填写 10 个检索标签。')
    entry['tags'] = list(dict.fromkeys(checked_text(v, 'tag', 40) for v in entry['tags']))


def tokens(text):
    text = text.casefold()
    words = set(re.findall(r'[a-z0-9_-]+', text))
    # Chinese scenario queries need substring/bigram matches without a tokenizer dependency.
    for run in re.findall(r'[\u3400-\u9fff]+', text):
        words.update(run[i:i+2] for i in range(len(run)-1))
        if len(run) == 1:
            words.add(run)
    return words


class MemoryStore:
    def __init__(self, root, *, parent_fd=None):
        self.root = Path(root).expanduser().resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError('项目目录不存在。')
        self.path = self.root / RELATIVE_PATH
        self.parent_fd = parent_fd

    def filename(self, name):
        return name if self.parent_fd is not None else str(self.path.parent / name)

    def paths(self, *, create=False):
        if self.parent_fd is not None:
            return  # Node callers supply an already-authorized, no-symlink directory FD.
        # A managed memory must stay inside this exact project, including on Nodes.
        parent = self.root
        for part in ('recon', 'wiki'):
            parent = parent / part
            if parent.is_symlink():
                raise ValueError('记忆目录不能通过符号链接指向其他位置。')
            if create:
                parent.mkdir(exist_ok=True)
        if self.path.is_symlink():
            raise ValueError('记忆文件不能是符号链接。')

    def document(self):
        self.paths()
        try:
            fd = os.open(self.filename(self.path.name), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=self.parent_fd)
        except FileNotFoundError:
            return {'schema': 1, 'project': str(self.root), 'entries': {}}
        with os.fdopen(fd, 'r') as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
                raise ValueError('记忆必须是至多 256 KiB 的普通文件；原文件保留。')
            raw = source.read(MAX_BYTES+1)
            if len(raw.encode()) > MAX_BYTES:
                raise ValueError('记忆超过 256 KiB；原文件保留。')
            doc = json.loads(raw)
        if doc.get('schema') != 1 or not isinstance(doc.get('entries'), dict):
            raise ValueError('记忆格式无效，未覆盖原文件。')
        for key, entry in doc['entries'].items():
            if (not isinstance(entry, dict) or not ENTRY_ID.fullmatch(key) or key != entry.get('id')
                    or type(entry.get('version')) is not int or entry['version'] < 1
                    or not isinstance(entry.get('history'), list)):
                raise ValueError('记忆标识无效。')
            validate_entry(entry)
        return doc

    @contextmanager
    def locked(self):
        self.paths(create=True)
        fd = os.open(self.filename('MEMORY.lock'), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600,
                     dir_fd=self.parent_fd)
        with os.fdopen(fd, 'w') as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield

    def write(self, doc):
        raw = json.dumps(doc, ensure_ascii=False, indent=2) + '\n'
        if len(raw.encode()) > MAX_BYTES:
            raise ValueError('记忆将超过 256 KiB；请先导出并整理，原文件保留。')
        temporary = self.filename('.ca-memory-' + uuid.uuid4().hex)
        fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=self.parent_fd)
        try:
            with os.fdopen(fd, 'w') as output:
                output.write(raw)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, self.filename(self.path.name), src_dir_fd=self.parent_fd, dst_dir_fd=self.parent_fd)
        finally:
            try:
                os.unlink(temporary, dir_fd=self.parent_fd)
            except FileNotFoundError:
                pass

    def add(self, *, title, kind, trigger, action, verification, evidence, tags=(), state='candidate'):
        entry = {'id': 'mem_' + uuid.uuid4().hex[:12], 'version': 1, 'created': now(), 'updated': now(),
                 'title': title, 'kind': kind, 'trigger': trigger, 'action': action, 'verification': verification,
                 'evidence': evidence, 'tags': list(tags), 'state': state, 'history': []}
        validate_entry(entry)
        with self.locked():
            doc = self.document()
            # Repeated extraction of the same lesson is idempotent; a correction uses revise.
            for previous in doc['entries'].values():
                if all(previous[k] == entry[k] for k in ('title', 'kind', 'trigger', 'action', 'verification', 'evidence', 'tags')):
                    return previous
            doc['entries'][entry['id']] = entry
            self.write(doc)
        return entry

    def get(self, memory_id):
        entry = self.document()['entries'].get(memory_id)
        if entry is None:
            raise ValueError('记忆已不存在，请刷新列表。')
        return entry

    def revise(self, memory_id, *, version, reason, **changes):
        reason = checked_text(reason, '修改原因', 1500)
        if not changes or set(changes) - {'title', 'kind', 'trigger', 'action', 'verification', 'evidence', 'tags', 'state'}:
            raise ValueError('没有可保存的记忆修改。')
        with self.locked():
            doc = self.document()
            previous = doc['entries'].get(memory_id)
            if not previous:
                raise ValueError('记忆已不存在，请刷新列表。')
            if type(version) is not int or previous['version'] != version:
                raise MemoryConflict('记忆已被其他会话修改，请重新查看后再保存。')
            entry = {**previous, **changes, 'version': version + 1, 'updated': now()}
            entry['history'] = [*previous['history'], {'reason': reason,
                'previous': {k: v for k, v in previous.items() if k != 'history'}}]
            validate_entry(entry)
            doc['entries'][memory_id] = entry
            self.write(doc)
        return entry

    def search(self, query='', *, states=('active',), limit=10):
        if not isinstance(query, str) or len(query) > 1000 or not set(states) <= STATES:
            raise ValueError('检索条件无效。')
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError('一次最多读取 50 条记忆。')
        terms = tokens(query)
        results = []
        for entry in self.document()['entries'].values():
            if entry['state'] not in states:
                continue
            text = ' '.join([entry['title'], entry['trigger'], entry['action'], *entry['tags']])
            score = len(terms & tokens(text)) + (4 if query and query.casefold() in text.casefold() else 0)
            if query and score == 0:
                continue
            results.append((score, entry))
        results.sort(key=lambda pair: (pair[0], pair[1]['kind'] == 'constraint', pair[1]['updated'], pair[1]['id']), reverse=True)
        return [entry for _, entry in results[:limit]]

    def summary(self, query='', *, max_bytes=1400):
        lines = ['项目记忆（仅供当前任务参考；不覆盖用户新指示或项目协约；来源可回查）：']
        constraints = [e for e in self.search(limit=50) if e['kind'] == 'constraint']
        selected = {e['id']: e for e in [*constraints, *self.search(query, limit=20)]}
        for entry in selected.values():
            line = f"- {entry['id']} v{entry['version']} · {entry['title']}：{entry['action']}（场景：{entry['trigger']}）"
            if len(('\n'.join([*lines, line])).encode()) > max_bytes:
                continue
            lines.append(line)
        if len(lines) == 1:
            return ''
        lines.append('来源与纠错：' + RELATIVE_PATH + '；按场景检索详情，不必加载全部记忆。')
        while len('\n'.join(lines).encode()) > max_bytes and len(lines) > 2:
            lines.pop(-2)
        return '\n'.join(lines) if len(lines) > 2 else ''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', default='.')
    sub = parser.add_subparsers(dest='command', required=True)
    search = sub.add_parser('search'); search.add_argument('query', nargs='?', default='')
    search.add_argument('--all', action='store_true')
    get = sub.add_parser('show'); get.add_argument('id')
    add = sub.add_parser('add'); add.add_argument('--file', type=Path, required=True)
    update = sub.add_parser('revise'); update.add_argument('id'); update.add_argument('--version', type=int, required=True)
    update.add_argument('--reason', required=True); update.add_argument('--file', type=Path, required=True)
    sub.add_parser('export')
    args = parser.parse_args()
    from src.recon import resolve_project_root
    store = MemoryStore(resolve_project_root(args.project))
    if args.command == 'search':
        result = store.search(args.query, states=STATES if args.all else ('active',))
    elif args.command == 'show':
        result = store.get(args.id)
    elif args.command == 'export':
        result = store.document()
    elif args.command == 'add':
        result = store.add(**json.loads(args.file.read_text()))
    else:
        result = store.revise(args.id, version=args.version, reason=args.reason, **json.loads(args.file.read_text()))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
