"""Guardian-only SSH orchestration; grants are never exposed as MCP arguments."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from pathlib import Path
import secrets
import shlex
import sqlite3
import tempfile

from . import bootstrap
from .errors import NodeProvisionError, NodeUnavailable
from .registry import SSH_HOST, NodeRegistry, private_json
from .proxy import NodeConnection
from .connection import ssh_argv, transport


class Provisioner:
    def __init__(self, registry=None, *, runner=None):
        self.registry = registry or NodeRegistry()
        self.runner = runner or self.ssh

    @staticmethod
    async def ssh(host, payload):
        source = base64.b64encode(Path(bootstrap.__file__).read_bytes()).decode('ascii')
        # The account's SSH shell may be fish, whose single-quoted backslashes
        # differ from POSIX sh. Keep source out of shell quoting entirely.
        loader = 'import base64;exec(base64.b64decode("' + source + '"))'
        command = [*ssh_argv(host), shlex.join(['env',
            'PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin', 'python3', '-c', loader])]
        process = None
        try:
            process = await asyncio.create_subprocess_exec(*command, stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, limit=4 * 1024 * 1024)
            out, error = await asyncio.wait_for(process.communicate(json.dumps(payload).encode()), timeout=75)
            if process.returncode:
                if b'SyntaxError' in error:
                    raise NodeProvisionError('bootstrap')
                if b'Permission denied' in error:
                    raise NodeProvisionError('ssh_auth')
                if b'Host key verification failed' in error or b'REMOTE HOST IDENTIFICATION' in error:
                    raise NodeProvisionError('ssh_identity')
                if b'python3' in error and (b'not found' in error or b'No such file' in error):
                    raise NodeProvisionError('python')
                raise ConnectionError()
            result = json.loads(out)
            if not result.get('ok'):
                raise NodeProvisionError(result.get('code', 'invalid'))
            return result['data']
        except (ConnectionError, OSError, ValueError, asyncio.TimeoutError):
            raise NodeUnavailable(payload.get('node_id', host if isinstance(host, str) else host['host']),
                uncertain=process is not None and payload['action'] in {'register', 'create_project', 'configure', 'execution'}) from None
        finally:
            if process and process.returncode is None:
                process.kill()
                await process.wait()

    def bundle(self):
        root = Path(__file__).resolve().parents[2]
        files = {'src/__init__.py': ''}
        for path in [root / 'src/stdio_mcp.py', root / 'src/project_memory.py',
                     *sorted((root / 'src/node_agent').glob('*.py'))]:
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
        if existing and existing.get('identity') and any(existing.get(k) != data[k] for k in ('identity', 'home')):
            raise NodeProvisionError('identity')
        if existing and existing.get('registered') and any(existing[k] != data[k] for k in ('identity', 'home', 'ssh_host')):
            raise NodeProvisionError('identity')
        revision, files = self.bundle()
        reply = await self.runner(transport(data), {'action': 'register', 'operation_id': operation_id,
            'node_id': data['id'], 'name': data['name'], 'identity': data['identity'], 'home': data['home'],
            'workspace_root': data['workspace_root'], 'revision': revision, 'files': files})
        if (reply['identity'] != data['identity'] or reply['node_id'] != data['id']
                or reply['ready'].get('node_id') != data['id'] or reply['workspace_root'] != data['workspace_root']):
            raise NodeProvisionError('identity')
        release = self.publish_local(revision, files)
        node = {k: data[k] for k in ('id', 'name', 'ssh_host', 'identity', 'home', 'workspace_root')}
        if data.get('ssh_connection'):
            node['ssh_connection'] = data['ssh_connection']
        node.update(registered=True, system=reply['system'], shell_sandbox=reply['shell_sandbox'],
                    remote_release=reply['release'], remote_python=reply['python'], socket=reply['socket'],
                    local_release=str(release), revision=revision)
        if existing and transport(existing) != transport(data):
            self.update_grant_connections(node['id'], transport(data))
        return self.registry.put(node)

    def update_grant_connections(self, node_id, connection):
        from .policy import load_config
        from .manage import inventory
        for grant in inventory(self.registry.grants):
            if grant['node_id'] == node_id:
                doc = load_config(grant['proxy_config'])
                doc['ssh_command'] = [*ssh_argv(connection), doc['ssh_command'][-1]]
                private_json(grant['proxy_config'], doc)

    async def health(self, node):
        if (not node.get('registered') or node.get('transport') == 'outbound_https') and node.get('legacy_config'):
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
        return await self.runner(transport(node), {'action': 'health', 'node_id': node['id'],
            'identity': node.get('identity'), 'workspace_root': node.get('workspace_root') or '~/workspace'})

    async def configure(self, data, operation_id):
        node = self.registry.get(data['id'])
        if not node or not node.get('registered') or any(node[k] != data[k] for k in ('identity', 'home')):
            raise NodeProvisionError('identity')
        reply = await self.runner(transport(data), {'action': 'configure', 'operation_id': operation_id,
            'node_id': data['id'], 'identity': data['identity'], 'home': data['home'],
            'workspace_root': data['workspace_root'], 'name': node['name']})
        if any(reply.get(k) != data[k] for k in ('identity', 'home', 'workspace_root')) or reply.get('node_id') != data['id']:
            raise NodeProvisionError('identity')
        # Each grant keeps its secret, roots, capabilities and bridge command.
        # Repeating this saved operation completes any interrupted local updates.
        if transport(node) != transport(data):
            self.update_grant_connections(node['id'], transport(data))
        return self.registry.configure({**node, 'ssh_host': data['ssh_host'],
            'ssh_connection': data.get('ssh_connection'), 'workspace_root': data['workspace_root']})

    async def verify_existing_connection(self, node, data):
        """Prove the new connection reaches an already-authorized Agent, read-only."""
        from .manage import inventory
        from .policy import load_config
        if not node:
            raise NodeProvisionError('removed')
        if node.get('registered'):
            await self.health({**node, 'ssh_host': data['ssh_host'], 'ssh_connection': data.get('ssh_connection')})
            return
        grant = next((g for g in inventory(self.registry.grants) if g['node_id'] == node['id'] and g['enabled']), None)
        if not grant:
            raise NodeProvisionError('permissions')
        doc = load_config(grant['proxy_config'])
        doc['ssh_command'] = [*ssh_argv(transport(data)), doc['ssh_command'][-1]]
        self.registry.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.TemporaryDirectory(prefix='.node-connection-', dir=self.registry.path.parent) as directory:
            path = Path(directory) / 'probe.json'
            private_json(path, doc)
            connection = NodeConnection(str(path))
            try:
                info = await connection.call('node.info')
                if info['node_id'] != node['id']:
                    raise NodeProvisionError('identity')
            finally:
                await connection.close()

    async def reconnect(self, data, operation_id):
        node = self.registry.get(data['id'])
        if not node:
            raise NodeProvisionError('identity')
        if node.get('identity') and any(node.get(k) != data[k] for k in ('identity', 'home')):
            raise NodeProvisionError('identity')
        info = await self.inspect(transport(data), None)
        if info['identity'] != data['identity'] or info['home'] != data['home']:
            raise NodeProvisionError('identity')
        if info.get('node_id') and info['node_id'] != node['id']:
            raise NodeProvisionError('identity')
        await self.verify_existing_connection(node, data)
        self.update_grant_connections(node['id'], transport(data))
        if node.get('registered'):
            return self.registry.configure({**node, 'ssh_host': data['ssh_host'],
                'ssh_connection': data.get('ssh_connection')})
        return self.registry.remember_connection(data)

    async def create_project(self, node_id, name, operation_id):
        node = self.registry.get(node_id)
        if not node or not node.get('registered'):
            raise NodeProvisionError('removed')
        project = 'project_' + operation_id
        path = self.registry.grants / (project + '--' + node_id + '.json')
        remote = str(Path(node['workspace_root']) / name)
        if path.exists():
            from .policy import load_config
            doc = load_config(path)
        else:
            capabilities = ['node.info', 'fs.read', 'fs.write']
            if node['shell_sandbox'] or node.get('execution_mode') == 'trusted_full':
                capabilities.append('shell.run')
            ssh = [*ssh_argv(transport(node)), shlex.join(['env', 'PYTHONPATH=' + node['remote_release'], node['remote_python'],
                                                '-m', 'src.node_agent', 'bridge', '--socket', node['socket']])]
            doc = {'node_id': node_id, 'project_id': project, 'ssh_command': ssh, 'local_release': node['local_release'],
                   'execution_mode': node.get('execution_mode', 'project'),
                   'execution_revision': node.get('execution_revision', 0),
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
            reply = await self.runner(transport(node), {'action': 'create_project', 'operation_id': operation_id,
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

    async def set_execution(self, data, operation_id):
        from .manage import inventory
        from .policy import load_config, EXECUTION_MODES
        node = self.registry.get(data['id'])
        if not node:
            raise NodeProvisionError('removed')
        if data['execution_mode'] not in EXECUTION_MODES:
            raise NodeProvisionError('invalid')
        info = await self.inspect(transport(node), None)
        if (info.get('node_id') != node['id'] or
                (node.get('identity') and info['identity'] != node['identity']) or
                (node.get('home') and info['home'] != node['home'])):
            raise NodeProvisionError('identity')
        await self.verify_existing_connection(node, {**node, **info})
        revision, files = self.bundle()
        reply = await self.runner(transport(node), {'action': 'execution', 'node_id': node['id'],
            'identity': info['identity'], 'home': info['home'], 'operation_id': operation_id,
            'execution_mode': data['execution_mode'], 'expected_mode': data['expected_mode'],
            'expected_revision': data['expected_revision'], 'revision': revision, 'files': files})
        if (reply.get('node_id') != node['id'] or reply.get('execution_mode') != data['execution_mode'] or
                reply.get('ready', {}).get('execution_mode') != data['execution_mode']):
            raise NodeProvisionError('identity')
        release = self.publish_local(revision, files)
        for item in inventory(self.registry.grants):
            if item['node_id'] == node['id']:
                doc = load_config(item['proxy_config'])
                doc.update(execution_mode=reply['execution_mode'], execution_revision=reply['execution_revision'],
                           local_release=str(release))
                private_json(item['proxy_config'], doc)
                self.refresh_contexts(item['proxy_config'], release)
        return self.registry.save_execution(node['id'], reply['execution_mode'], reply['execution_revision'])

    def refresh_contexts(self, proxy_config, release):
        """Reload only this node's MCP in managed server contexts, keeping sessions."""
        setup = self.registry.path.parent / 'projects.json'
        if not setup.exists():
            return
        thread_config = json.loads(setup.read_text()).get('threads_config')
        if not thread_config:
            return
        state = Path(json.loads(Path(thread_config).read_text())['state'])
        with sqlite3.connect(state.resolve().as_uri() + '?mode=ro', uri=True) as db:
            directories = [row[0] for row in db.execute('SELECT DISTINCT directory FROM logical_threads')]
        for directory in directories:
            path = Path(directory) / 'opencode.json'
            if not path.is_file() or path.is_symlink():
                continue
            config = json.loads(path.read_text())
            changed = False
            for server in config.get('mcp', {}).get('servers', {}).values():
                command = server.get('command', [])
                if '--config' not in command or command[command.index('--config')+1:] != [str(proxy_config)]:
                    continue
                environment = server.setdefault('environment', {})
                if environment.get('PYTHONPATH') != str(release):
                    environment['PYTHONPATH'] = str(release)
                    changed = True
            if changed:
                private_json(path, config)
