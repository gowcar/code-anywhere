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

    def document(self):
        if not self.path.exists():
            return {'version': 1, 'nodes': {}}
        data = load_config(self.path)
        if data.get('version') != 1 or not isinstance(data.get('nodes'), dict):
            raise ValueError('Unsupported Node registry')
        return data

    def registered(self):
        return self.document()['nodes']

    def all(self):
        data = self.document()
        nodes = data['nodes']
        # Existing Project Grants retain their identity and permissions. They
        # are discoverable but never silently authorize a parent workspace.
        for grant in inventory(self.grants):
            nid = grant['node_id']
            if nid in data.get('removed', {}):
                continue
            projects = nodes.setdefault(nid, {}).setdefault('projects', [])
            projects.append({'id': grant['project_id'], 'directories': grant['roots'], 'enabled': grant['enabled']})
            doc = load_config(grant['proxy_config'])
            if doc.get('relay_url'):
                nodes[nid].update(transport='outbound_https', relay_url=doc['relay_url'])
                nodes[nid].setdefault('legacy_config', grant['proxy_config'])
            if nodes[nid].get('id'):
                continue
            command = doc['ssh_command']
            alias = command[-2] if len(command) >= 3 and Path(command[0]).name == 'ssh' else None
            if not alias or not SSH_HOST.fullmatch(alias):
                alias = None
            label = Path(grant['roots'][0]).name if grant['roots'] else '现有项目'
            nodes[nid].update(id=nid, name=data.get('labels', {}).get(nid, '已接入设备 · ' + label),
                             ssh_host=alias, registered=False, workspace_root=None,
                             legacy_config=grant['proxy_config'])
            nodes[nid].update(data.get('connections', {}).get(nid, {}))
        for node in nodes.values():
            node.setdefault('projects', [])
            node.update(data.get('execution_settings', {}).get(node['id'], {}))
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
            data = self.document()
            nodes = data['nodes']
            existing = nodes.get(node['id'])
            if existing and any(existing.get(k) != node.get(k) for k in ('ssh_host', 'home', 'identity')):
                raise ValueError('Existing Node identity or connection differs; re-pair explicitly')
            if any(n['id'] != node['id'] and n['name'] == node['name'] for n in nodes.values()):
                raise ValueError('Node name already exists')
            nodes[node['id']] = {k: v for k, v in node.items() if k != 'projects'}
            if node['id'] in data.get('removed', {}):
                raise ValueError('Restore the removed Node before registering it')
            private_json(self.path, data)
        return node

    def rename(self, node_id, name):
        if not isinstance(name, str) or not 1 <= len(name) <= 80 or name != name.strip() or not all(c.isprintable() for c in name):
            raise ValueError('名字请使用1到80个可见字符，首尾不要留空格。')
        with self.locked():
            nodes = self.all()
            if not any(n['id'] == node_id for n in nodes):
                raise ValueError('该节点已被移除，请刷新列表。')
            if any(n['id'] != node_id and n['name'] == name for n in nodes):
                raise ValueError('这个节点名字已被使用，请换一个。')
            data = self.document()
            if node_id in data['nodes']:
                data['nodes'][node_id]['name'] = name
            else:
                data.setdefault('labels', {})[node_id] = name
            private_json(self.path, data)
        return self.get(node_id)

    def configure(self, node):
        """Save a same-device configuration verified by the provisioner."""
        if not IDENTIFIER.fullmatch(node['id']) or not SSH_HOST.fullmatch(node['ssh_host']):
            raise ValueError('Invalid Node configuration')
        with self.locked():
            data = self.document()
            current = data['nodes'].get(node['id'])
            if not current or any(current.get(k) != node.get(k) for k in ('identity', 'home')):
                raise ValueError('Existing Node identity differs')
            data['nodes'][node['id']] = {k: v for k, v in {**current, **node}.items() if k != 'projects'}
            private_json(self.path, data)
        return self.get(node['id'])

    def remember_connection(self, node):
        with self.locked():
            current = self.get(node['id'])
            if not current or current.get('registered'):
                raise ValueError('Expected an existing project-connected device')
            if current.get('identity') and current['identity'] != node['identity']:
                raise ValueError('Existing device identity differs')
            data = self.document()
            data.setdefault('connections', {})[node['id']] = {k: node.get(k) for k in
                ('ssh_host', 'ssh_connection', 'identity', 'home')}
            private_json(self.path, data)
        return self.get(node['id'])

    def remove(self, node_id):
        """Remove a management entry; retain all project grants and remote data."""
        with self.locked():
            node = self.get(node_id)
            if not node:
                return
            data = self.document()
            data['nodes'].pop(node_id, None)
            data.setdefault('removed', {})[node_id] = node
            private_json(self.path, data)

    def save_execution(self, node_id, mode, revision):
        from .policy import EXECUTION_MODES
        if mode not in EXECUTION_MODES or type(revision) is not int or revision < 0:
            raise ValueError('Invalid execution settings')
        with self.locked():
            if not self.get(node_id):
                raise ValueError('Node was removed')
            data = self.document()
            data.setdefault('execution_settings', {})[node_id] = {
                'execution_mode': mode, 'execution_revision': revision}
            private_json(self.path, data)
        return self.get(node_id)

    def removed(self):
        return list(self.document().get('removed', {}).values())

    def restore(self, node_id):
        with self.locked():
            data = self.document()
            node = data.get('removed', {}).get(node_id)
            if not node:
                return self.get(node_id)
            if any(n['name'] == node['name'] for n in self.all()):
                raise ValueError('同名节点已存在，请先为当前节点改名。')
            if node.get('registered'):
                data['nodes'][node_id] = {k: v for k, v in node.items() if k != 'projects'}
            data['removed'].pop(node_id)
            private_json(self.path, data)
        return self.get(node_id)
