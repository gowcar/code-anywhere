"""Named device registrations, independent of per-project signing grants."""
from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
import re
import tempfile
from contextlib import contextmanager

from .manage import inventory
from .policy import load_config

IDENTIFIER = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{1,62}\Z')
SSH_HOST = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z')


def private_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(prefix='.' + path.name + '-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as output:
            json.dump(value, output, ensure_ascii=False, indent=2)
            output.write('\n')
            output.flush()
            os.fsync(output.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


class NodeRegistry:
    def __init__(self, path=None, grants=None):
        self.path = Path(path or Path.home() / '.config/code-anywhere/node-registry.json')
        self.grants = Path(grants or self.path.parent / 'nodes')

    def registered(self):
        if not self.path.exists():
            return {}
        data = load_config(self.path)
        if data.get('version') != 1 or not isinstance(data.get('nodes'), dict):
            raise ValueError('Unsupported Node registry')
        return data['nodes']

    def all(self):
        nodes = self.registered()
        # Existing Project Grants retain their identity and permissions. They
        # are discoverable but never silently authorize a parent workspace.
        for grant in inventory(self.grants):
            nid = grant['node_id']
            if nid in nodes:
                continue
            doc = load_config(grant['proxy_config'])
            command = doc['ssh_command']
            alias = command[-2] if len(command) >= 3 and Path(command[0]).name == 'ssh' else None
            if not alias or not SSH_HOST.fullmatch(alias):
                alias = None
            nodes[nid] = {'id': nid, 'name': nid, 'ssh_host': alias, 'registered': False,
                          'workspace_root': None, 'legacy_config': grant['proxy_config']}
        return list(nodes.values())

    def get(self, node_id):
        return next((n for n in self.all() if n['id'] == node_id), None)

    @contextmanager
    def locked(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock = self.path.with_suffix('.lock')
        fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'w') as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield

    def put(self, node):
        if not IDENTIFIER.fullmatch(node['id']) or not SSH_HOST.fullmatch(node['ssh_host']):
            raise ValueError('Invalid Node identity or SSH connection')
        if not isinstance(node.get('name'), str) or not 1 <= len(node['name']) <= 80:
            raise ValueError('A Node name is required')
        with self.locked():
            nodes = self.registered()
            existing = nodes.get(node['id'])
            if existing and any(existing.get(k) != node.get(k) for k in ('ssh_host', 'home', 'identity')):
                raise ValueError('Existing Node identity or connection differs; re-pair explicitly')
            if any(n['id'] != node['id'] and n['name'] == node['name'] for n in nodes.values()):
                raise ValueError('Node name already exists')
            nodes[node['id']] = node
            private_json(self.path, {'version': 1, 'nodes': nodes})
        return node
