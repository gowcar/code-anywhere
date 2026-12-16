"""Guardian-only SSH orchestration; grants are never exposed as MCP arguments."""
from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
import secrets
import shlex

from . import bootstrap
from .errors import NodeProvisionError, NodeUnavailable
from .registry import SSH_HOST, NodeRegistry, private_json
from .proxy import NodeConnection


class Provisioner:
    def __init__(self, registry=None, *, runner=None):
        self.registry = registry or NodeRegistry()
        self.runner = runner or self.ssh

    @staticmethod
    async def ssh(host, payload):
        if not SSH_HOST.fullmatch(host):
            raise ValueError('Use an SSH alias or hostname without shell syntax')
        source = Path(bootstrap.__file__).read_text()
        command = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
                   '-o', 'ConnectTimeout=8', '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=2',
                   host, shlex.join(['python3', '-c', source])]
        process = None
        try:
            process = await asyncio.create_subprocess_exec(*command, stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, limit=4 * 1024 * 1024)
            out, _ = await asyncio.wait_for(process.communicate(json.dumps(payload).encode()), timeout=75)
            if process.returncode:
                raise ConnectionError()
            result = json.loads(out)
            if not result.get('ok'):
                raise NodeProvisionError(result.get('code', 'invalid'))
            return result['data']
        except (ConnectionError, OSError, ValueError, asyncio.TimeoutError):
            raise NodeUnavailable(payload.get('node_id', host),
                uncertain=process is not None and payload['action'] in {'register', 'create_project'}) from None
        finally:
            if process and process.returncode is None:
                process.kill()
                await process.wait()

    def bundle(self):
        root = Path(__file__).resolve().parents[2]
        files = {'src/__init__.py': ''}
        for path in [root / 'src/stdio_mcp.py', *sorted((root / 'src/node_agent').glob('*.py'))]:
            files[str(path.relative_to(root))] = path.read_text()
        digest = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()[:24]
        return digest, {name: {'data': value, 'sha256': hashlib.sha256(value.encode()).hexdigest()}
                        for name, value in files.items()}

    async def inspect(self, host, workspace='~/workspace'):
        return await self.runner(host, {'action': 'inspect', 'workspace_root': workspace})

    def publish_local(self, revision=None, files=None):
        if revision is None or files is None:
            revision, files = self.bundle()
        release = self.registry.path.parent / 'node-releases' / revision
        for name, item in files.items():
            path = release / name
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if path.exists() and path.read_text() != item['data']:
                raise NodeProvisionError('identity')
            path.write_text(item['data'])
            path.chmod(0o600)
        return release

    async def register(self, data, operation_id):
        existing = self.registry.get(data['id'])
        if existing and existing.get('registered') and any(existing[k] != data[k] for k in ('identity', 'home', 'ssh_host')):
            raise NodeProvisionError('identity')
        revision, files = self.bundle()
        reply = await self.runner(data['ssh_host'], {'action': 'register', 'operation_id': operation_id,
            'node_id': data['id'], 'name': data['name'], 'identity': data['identity'], 'home': data['home'],
            'workspace_root': data['workspace_root'], 'revision': revision, 'files': files})
        if (reply['identity'] != data['identity'] or reply['node_id'] != data['id']
                or reply['ready'].get('node_id') != data['id'] or reply['workspace_root'] != data['workspace_root']):
            raise NodeProvisionError('identity')
        release = self.publish_local(revision, files)
        node = {k: data[k] for k in ('id', 'name', 'ssh_host', 'identity', 'home', 'workspace_root')}
        node.update(registered=True, system=reply['system'], shell_sandbox=reply['shell_sandbox'],
                    remote_release=reply['release'], remote_python=reply['python'], socket=reply['socket'],
                    local_release=str(release), revision=revision)
        return self.registry.put(node)

    async def health(self, node):
        if not node.get('registered') and node.get('legacy_config'):
            # Old Agents predate node.health but already support signed
            # project-bound node.info. Check them without installing anything.
            connection = NodeConnection(node['legacy_config'])
            try:
                ready = await connection.call('node.info')
                if ready.get('node_id') != node['id']:
                    raise NodeProvisionError('identity')
                return {'hostname': node['name'], 'system': ready['os'], 'ready': ready}
            finally:
                await connection.close()
        return await self.runner(node['ssh_host'], {'action': 'health', 'node_id': node['id'],
            'identity': node.get('identity'), 'workspace_root': node.get('workspace_root') or '~/workspace'})

    async def create_project(self, node_id, name, operation_id):
        node = self.registry.get(node_id)
        if not node or not node.get('registered'):
            raise NodeProvisionError('identity')
        project = 'project_' + operation_id
        path = self.registry.grants / (project + '--' + node_id + '.json')
        remote = str(Path(node['workspace_root']) / name)
        if path.exists():
            from .policy import load_config
            doc = load_config(path)
        else:
            capabilities = ['node.info', 'fs.read', 'fs.write']
            if node['shell_sandbox']:
                capabilities.append('shell.run')
            ssh = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
                   '-o', 'ConnectTimeout=8', '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=2',
                   node['ssh_host'], shlex.join(['env', 'PYTHONPATH=' + node['remote_release'], node['remote_python'],
                                                '-m', 'src.node_agent', 'bridge', '--socket', node['socket']])]
            doc = {'node_id': node_id, 'project_id': project, 'ssh_command': ssh, 'local_release': node['local_release'],
                   'provisioning': {'operation_id': operation_id, 'status': 'pending'},
                   'projects': {project: {'enabled': True, 'secret': secrets.token_urlsafe(48),
                                         'roots': [remote], 'capabilities': capabilities}}}
            # A pending, unique grant is safe to persist before the remote call;
            # it is not attached to an Agent until creation is verified.
            private_json(path, doc)
        grant = doc['projects'][project]
        if doc['node_id'] != node_id:
            raise NodeProvisionError('scope')
        if grant['roots'] != [remote]:
            if doc.get('provisioning', {}).get('status') != 'rejected_exists':
                raise NodeProvisionError('scope')
            grant['roots'] = [remote]
            doc['provisioning']['status'] = 'pending'
            private_json(path, doc)
        try:
            reply = await self.runner(node['ssh_host'], {'action': 'create_project', 'operation_id': operation_id,
                'node_id': node_id, 'identity': node['identity'], 'workspace_root': node['workspace_root'],
                'name': name, 'project_id': project, 'grant': grant})
        except NodeProvisionError as exc:
            if exc.code == 'exists':
                doc['provisioning'] = {'operation_id': operation_id, 'status': 'rejected_exists'}
                private_json(path, doc)
            raise
        if reply.get('directory') != remote or reply.get('node_id') != node_id:
            raise NodeProvisionError('identity')
        doc['provisioning'] = {'operation_id': operation_id, 'status': 'created'}
        private_json(path, doc)
        connection = NodeConnection(str(path))
        try:
            info = await connection.call('node.info')
            brain = await connection.call('fs.read', {'path': remote + '/recon/PROGRESS.md'})
            if info['node_id'] != node_id or info['roots'] != [remote] or not brain.get('content', '').strip():
                raise NodeProvisionError('identity')
        finally:
            await connection.close()
        return {'node_id': node_id, 'node_name': node['name'], 'remote_directory': remote,
                'node_config': str(path), 'project_id': project,
                'brain': {'node_config': str(path), 'path': remote + '/recon/PROGRESS.md'}}
