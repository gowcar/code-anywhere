import asyncio
import copy
import json
import os
from pathlib import Path
import sqlite3
import shlex
import subprocess
from contextlib import redirect_stdout
from io import StringIO
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from src.node_agent import bootstrap
from src.node_agent.errors import NodeProvisionError, NodeUnavailable
from src.node_agent.provision import Provisioner
from src.node_agent.registry import NodeRegistry, private_json
from src.node_agent.proxy import NodeConnection
from src.node_agent.connection import Enrollment, authorize_command, ssh_argv


class ProvisioningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve() / 'remote'
        self.home.mkdir()
        self.root = self.home / 'workspace'
        self.root.mkdir()
        self.config = self.home / '.config/code-anywhere/node-agent.json'
        self.doc = {'node_id': 'test-node', 'identity': 'a' * 64, 'workspace_root': str(self.root),
                    'projects': {'existing': {'secret': 'keep-this-grant', 'enabled': False}}}
        private_json(self.config, self.doc)
        self.patch_home = patch.object(bootstrap.Path, 'home', return_value=self.home)
        self.patch_identity = patch.object(bootstrap, 'identity', return_value='a' * 64)
        self.patch_home.start()
        self.patch_identity.start()
        self.addCleanup(self.patch_home.stop)
        self.addCleanup(self.patch_identity.stop)
        self.operation = 'b' * 32

    def request(self, **updates):
        request = {'action': 'create_project', 'operation_id': self.operation, 'node_id': 'test-node',
                   'identity': 'a' * 64, 'workspace_root': str(self.root), 'name': 'remote-project',
                   'project_id': 'project_' + self.operation,
                   'grant': {'enabled': True, 'secret': 'x' * 48,
                             'roots': [str(self.root / 'remote-project')],
                             'capabilities': ['node.info', 'fs.read', 'fs.write']}}
        return {**request, **updates}

    def test_remote_creation_is_idempotent_and_keeps_one_authoritative_brain(self):
        one = bootstrap.handle(self.request())
        brain = Path(one['brain'])
        self.assertIn('当前位置', brain.read_text())
        brain.write_text('User progress after initial creation')
        two = bootstrap.handle(self.request())
        self.assertEqual(one, two)
        self.assertEqual(brain.read_text(), 'User progress after initial creation')
        config = json.loads(self.config.read_text())
        self.assertEqual(config['projects']['existing'], self.doc['projects']['existing'])
        self.assertEqual(len(config['projects']), 2)
        self.assertEqual(config['projects']['project_' + self.operation]['roots'], [str(self.root / 'remote-project')])
        self.assertEqual(self.config.stat().st_mode & 0o077, 0)

    def test_existing_directory_and_symlink_are_never_adopted(self):
        project = self.root / 'remote-project'
        project.mkdir()
        (project / 'keep.txt').write_text('user source')
        with self.assertRaises(bootstrap.Failure) as failure:
            bootstrap.handle(self.request())
        self.assertEqual(failure.exception.code, 'exists')
        self.assertEqual((project / 'keep.txt').read_text(), 'user source')
        self.assertFalse((project / 'recon').exists())
        project.rename(self.root / 'keep')
        project.symlink_to(self.root / 'keep', target_is_directory=True)
        with self.assertRaises(bootstrap.Failure):
            bootstrap.handle(self.request())

    def test_identity_scope_and_invalid_grant_fail_before_creating_files(self):
        bad = copy.deepcopy(self.request())
        bad['grant']['roots'] = [str(self.home)]
        for request in [self.request(identity='bad'), self.request(workspace_root=str(self.home)),
                        self.request(name='../escape'), bad]:
            with self.subTest(request=request.keys()), self.assertRaises(bootstrap.Failure):
                bootstrap.handle(request)
        self.assertFalse((self.root / 'remote-project').exists())
        self.assertEqual(json.loads(self.config.read_text()), self.doc)

    def test_registration_preserves_existing_project_grants_and_rejects_device_replacement(self):
        request = {'action': 'register', 'node_id': 'test-node', 'name': '工作电脑',
                   'identity': 'a' * 64, 'home': str(self.home), 'workspace_root': str(self.root),
                   'revision': 'c' * 24, 'files': {}, 'operation_id': self.operation}
        with patch.object(bootstrap, 'service', return_value={'node_id': 'test-node'}) as service:
            result = bootstrap.handle(request)
        self.assertEqual(result['node_id'], 'test-node')
        self.assertEqual(json.loads(self.config.read_text())['projects'], self.doc['projects'])
        service.assert_called_once()
        saved = self.config.read_text()
        with self.assertRaises(bootstrap.Failure):
            bootstrap.handle({**request, 'node_id': 'another-node'})
        self.assertEqual(self.config.read_text(), saved)

    def test_busy_node_registration_never_restarts_its_running_jobs(self):
        state = self.home / '.local/share/code-anywhere/node-agent/state'
        state.mkdir(parents=True)
        with sqlite3.connect(state / 'jobs.sqlite3') as db:
            db.execute('CREATE TABLE job(status TEXT)')
            db.execute("INSERT INTO job VALUES ('running')")
        request = {'action': 'register', 'node_id': 'test-node', 'name': 'test', 'identity': 'a' * 64,
                   'home': str(self.home), 'workspace_root': str(self.root), 'revision': 'c' * 24,
                   'files': {}, 'operation_id': self.operation}
        before = self.config.read_text()
        with patch.object(bootstrap, 'service') as service, self.assertRaises(bootstrap.Failure) as failure:
            bootstrap.handle(request)
        self.assertEqual(failure.exception.code, 'busy')
        self.assertEqual(self.config.read_text(), before)
        service.assert_not_called()

    def test_workspace_configuration_does_not_restart_agent_move_files_or_expand_existing_grants(self):
        new_root = self.home / 'new-workspace'
        request = {'action': 'configure', 'node_id': 'test-node', 'name': 'm4', 'identity': 'a'*64,
            'home': str(self.home), 'workspace_root': str(new_root)}
        with patch.object(bootstrap, 'service') as service:
            info = bootstrap.handle(request)
        self.assertEqual(info['workspace_root'], str(new_root))
        self.assertTrue(new_root.is_dir())
        self.assertTrue(self.root.is_dir())
        self.assertEqual(json.loads(self.config.read_text())['projects'], self.doc['projects'])
        service.assert_not_called()

    def test_connection_inspection_accepts_no_workspace_without_remote_writes(self):
        before = self.config.read_bytes()
        with patch.object(bootstrap, 'workspace', side_effect=AssertionError('must not resolve a workspace')):
            result = bootstrap.handle({'action': 'inspect', 'workspace_root': None})
        self.assertIsNone(result['workspace_root'])
        self.assertEqual(result['identity'], 'a'*64)
        self.assertEqual(self.config.read_bytes(), before)


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.registry = NodeRegistry(self.root / 'node-registry.json')
        self.node = {'id': 'work-mac', 'name': '工作 Mac', 'ssh_host': 'work-mac-ssh',
                     'identity': 'a' * 64, 'home': '/Users/test', 'workspace_root': '/Users/test/workspace',
                     'registered': True}

    def test_node_identity_is_independent_of_projects_and_rejects_collisions(self):
        self.registry.put(self.node)
        self.registry.put(self.node)
        self.assertEqual(len(self.registry.all()), 1)
        self.assertEqual(self.registry.get('work-mac')['name'], '工作 Mac')
        self.assertEqual(self.registry.path.stat().st_mode & 0o077, 0)
        with self.assertRaises(ValueError):
            self.registry.put({**self.node, 'identity': 'another-machine'})
        with self.assertRaises(ValueError):
            self.registry.put({**self.node, 'id': 'other-mac'})

    def test_legacy_grant_is_visible_without_authorizing_its_parent_directory(self):
        private_json(self.registry.grants / 'old.json', {'node_id': 'work-mac', 'project_id': 'old',
            'ssh_command': ['ssh', '-T', 'work-mac-ssh', 'python3 bridge'],
            'projects': {'old': {'enabled': True, 'secret': 's' * 48, 'roots': ['/Users/test/workspace/old']}}})
        node = self.registry.get('work-mac')
        self.assertFalse(node['registered'])
        self.assertIsNone(node['workspace_root'])
        self.assertEqual(node['ssh_host'], 'work-mac-ssh')
        self.assertNotIn('secret', json.dumps(self.registry.all()))
        self.assertFalse(self.registry.path.exists())

    def test_name_legacy_device_m4_and_remove_restore_without_changing_its_project_access(self):
        path = self.registry.grants / 'existing.json'
        private_json(path, {'node_id': 'work-mac', 'project_id': 'misc',
            'ssh_command': ['ssh', '-T', 'seatalk-m4', 'python3 bridge'],
            'projects': {'misc': {'enabled': True, 'secret': 's'*48, 'roots': ['/Users/test/workspace/misc']}}})
        original = path.read_bytes()
        node = self.registry.rename('work-mac', 'm4')
        self.assertEqual(node['name'], 'm4')
        self.assertFalse(node['registered'])
        self.assertIsNone(node['workspace_root'])
        self.assertEqual(node['projects'][0]['directories'], ['/Users/test/workspace/misc'])
        self.registry.remove('work-mac')
        self.assertEqual(self.registry.all(), [])
        self.assertEqual(NodeRegistry(self.registry.path).all(), [])
        self.registry.restore('work-mac')
        self.assertEqual(self.registry.get('work-mac')['name'], 'm4')
        self.assertEqual(path.read_bytes(), original)

    def test_registered_device_metadata_changes_keep_its_verified_identity_and_hide_removed_entries(self):
        self.registry.put(self.node)
        renamed = self.registry.rename('work-mac', 'm4')
        self.assertEqual(renamed['identity'], self.node['identity'])
        self.assertEqual(renamed['ssh_host'], self.node['ssh_host'])
        self.registry.remove('work-mac')
        self.assertIsNone(self.registry.get('work-mac'))
        self.registry.restore('work-mac')
        self.assertEqual(self.registry.get('work-mac')['name'], 'm4')
        self.assertTrue(self.registry.get('work-mac')['registered'])

    def test_duplicate_or_invalid_names_do_not_change_any_device(self):
        self.registry.put(self.node)
        self.registry.put({**self.node, 'id': 'home-mac', 'name': '家中电脑'})
        before = self.registry.path.read_bytes()
        for name in ['家中电脑', ' m4', 'm4\n', '']:
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.registry.rename('work-mac', name)
        self.assertEqual(self.registry.path.read_bytes(), before)


class OfflineTests(unittest.IsolatedAsyncioTestCase):
    async def test_read_offline_is_clear_and_failed_write_is_not_misreported_as_unexecuted(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'node.json'
            private_json(path, {'node_id': 'work-mac', 'project_id': 'p', 'ssh_command': ['false'],
                'projects': {'p': {'enabled': True, 'secret': 's' * 48, 'roots': [root],
                                  'capabilities': ['node.info', 'fs.read', 'fs.write']}}})
            connection = NodeConnection(path)
            for method, params, uncertain in [('fs.read', {'path': root + '/x'}, False),
                                              ('fs.write', {'path': root + '/x', 'content': 'no replay'}, False)]:
                with self.assertRaises(NodeUnavailable) as failure:
                    await connection.call(method, params)
                self.assertEqual(failure.exception.uncertain, uncertain)
                self.assertIn('work-mac', str(failure.exception))
                self.assertIn('结果待确认' if uncertain else '不在线', str(failure.exception))
            self.assertFalse((Path(root) / 'x').exists())

    async def test_disconnect_after_write_dispatch_is_reported_as_unconfirmed_without_replay(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/'node.json'
            private_json(path, {'node_id':'work-mac','project_id':'p','ssh_command':['ssh','mac'],
                'projects':{'p':{'enabled':True,'secret':'s'*48,'roots':[root],
                                 'capabilities':['node.info','fs.write']}}})
            class Process:
                returncode = None
                writes = []
                def __init__(self):
                    self.stdin = self
                    self.stdout = self
                def write(self, raw): self.writes.append(json.loads(raw))
                async def drain(self): pass
                async def readline(self):
                    request=self.writes[-1]
                    if request['method']=='node.info':
                        return (json.dumps({'id':request['id'],'result':{'node_id':'work-mac'}})+'\n').encode()
                    return b''
                def kill(self): self.returncode=-9
                async def wait(self): return self.returncode
            process=Process()
            with patch('src.node_agent.proxy.asyncio.create_subprocess_exec',AsyncMock(return_value=process)):
                with self.assertRaises(NodeUnavailable) as failure:
                    await NodeConnection(path).call('fs.write',{'path':root+'/x','content':'once'})
            self.assertTrue(failure.exception.uncertain)
            self.assertEqual([x['method'] for x in process.writes],['node.info','fs.write'])
            self.assertIn('结果待确认',str(failure.exception))

    async def test_registration_rechecks_existing_device_before_any_remote_mutation(self):
        with tempfile.TemporaryDirectory() as root:
            registry = NodeRegistry(Path(root) / 'registry.json')
            original = {'id': 'work-mac', 'name': 'Mac', 'ssh_host': 'work-mac', 'home': '/Users/a',
                        'identity': 'a' * 64, 'workspace_root': '/Users/a/workspace', 'registered': True}
            registry.put(original)
            runner = AsyncMock()
            provision = Provisioner(registry, runner=runner)
            with self.assertRaises(NodeProvisionError):
                await provision.register({**original, 'identity': 'b' * 64}, 'c' * 32)
            runner.assert_not_awaited()

    async def test_definite_existing_directory_allows_rename_without_replacing_a_live_grant(self):
        with tempfile.TemporaryDirectory() as raw:
            registry = NodeRegistry(Path(raw)/'registry.json')
            node = {'id':'work-mac','name':'Mac','ssh_host':'mac','home':'/Users/a','identity':'a'*64,
                    'workspace_root':'/Users/a/workspace','registered':True,'shell_sandbox':True,
                    'remote_release':'/private/release','remote_python':'/usr/bin/python3','socket':'/private/socket',
                    'local_release':'/private/local-release'}
            node['ssh_connection'] = {'host':'127.0.0.1','user':'user','port':2222,
                                     'identity_file':'/private/key','known_hosts':'/private/hosts'}
            registry.put(node)
            runner = AsyncMock(side_effect=NodeProvisionError('exists'))
            provision = Provisioner(registry,runner=runner)
            operation = 'd'*32
            with self.assertRaises(NodeProvisionError):
                await provision.create_project('work-mac','existing',operation)
            self.assertEqual(runner.await_args.args[0], node['ssh_connection'])
            path = registry.grants/('project_'+operation+'--work-mac.json')
            before = json.loads(path.read_text())
            runner.side_effect = None
            runner.return_value = {'node_id':'work-mac','directory':'/Users/a/workspace/new-name'}
            class Connection:
                def __init__(self, path):
                    doc=json.loads(Path(path).read_text())
                    self.value=doc['projects'][doc['project_id']]
                async def call(self,method,params=None):
                    return {'node_id':'work-mac','roots':self.value['roots']} if method=='node.info' else {'content':'remote brain'}
                async def close(self): pass
            with patch('src.node_agent.provision.NodeConnection',Connection):
                result = await provision.create_project('work-mac','new-name',operation)
            after = json.loads(path.read_text())
            self.assertEqual(before['projects']['project_'+operation]['secret'],after['projects']['project_'+operation]['secret'])
            self.assertEqual(result['remote_directory'],'/Users/a/workspace/new-name')
            with self.assertRaises(NodeProvisionError):
                await provision.create_project('work-mac','third-name',operation)

    async def test_legacy_node_health_uses_existing_signed_grant_without_installation(self):
        with tempfile.TemporaryDirectory() as root:
            provision = Provisioner(NodeRegistry(Path(root)/'nodes.json'),runner=AsyncMock())
            class ExistingConnection:
                def __init__(self,path): self.path=path
                async def call(self,method):
                    if method!='node.info':raise AssertionError(method)
                    return {'node_id':'work-mac','os':'Darwin'}
                async def close(self): pass
            node={'id':'work-mac','name':'工作 Mac','registered':False,'legacy_config':'/private/project.json'}
            with patch('src.node_agent.provision.NodeConnection',ExistingConnection):
                result=await provision.health(node)
            self.assertEqual(result['system'],'Darwin')
            self.assertEqual(result['ready']['node_id'],'work-mac')
            provision.runner.assert_not_awaited()

    async def test_verified_connection_change_preserves_project_secrets_roots_and_bridge(self):
        with tempfile.TemporaryDirectory() as root:
            registry = NodeRegistry(Path(root)/'registry.json')
            node = {'id':'work-mac','name':'m4','ssh_host':'old-host','home':'/Users/a','identity':'a'*64,
                    'workspace_root':'/Users/a/workspace','registered':True}
            registry.put(node)
            grant = registry.grants/'misc.json'
            original = {'node_id':'work-mac','project_id':'misc','local_release':'/private/release',
                'ssh_command':['ssh','old-host','existing bridge command'],
                'projects':{'misc':{'secret':'s'*48,'enabled':True,'roots':['/Users/a/workspace/misc'],
                                   'capabilities':['node.info','fs.read']}}}
            private_json(grant, original)
            reply = {'node_id':'work-mac','identity':'a'*64,'home':'/Users/a','workspace_root':'/Users/a/new'}
            runner = AsyncMock(return_value=reply)
            provision = Provisioner(registry,runner=runner)
            data = {**node,'ssh_host':'new-host','workspace_root':'/Users/a/new'}
            await provision.configure(data,'e'*32)
            updated = json.loads(grant.read_text())
            self.assertEqual(updated['projects'], original['projects'])
            self.assertEqual(updated['ssh_command'][-2:], ['new-host','existing bridge command'])
            self.assertEqual(registry.get('work-mac')['workspace_root'],'/Users/a/new')
            self.assertEqual(len(registry.get('work-mac')['projects']),1)
            saved = grant.read_bytes()
            await provision.configure(data,'e'*32)
            self.assertEqual(grant.read_bytes(),saved)
            runner.reset_mock()
            with self.assertRaises(NodeProvisionError):
                await provision.configure({**data,'identity':'b'*64},'f'*32)
            runner.assert_not_awaited()


class ReconnectionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.registry = NodeRegistry(self.root / 'registry.json')
        self.path = self.registry.grants / 'misc.json'
        self.original = {'node_id': 'work-mac', 'project_id': 'misc', 'local_release': '/private/release',
            'ssh_command': ['ssh', 'old-host', 'existing bridge command'],
            'projects': {'misc': {'secret': 's'*48, 'enabled': True, 'roots': ['/Users/a/misc'],
                                 'capabilities': ['node.info', 'fs.read']}}}
        private_json(self.path, self.original)
        self.registry.rename('work-mac', 'm4')
        self.data = {'id': 'work-mac', 'name': 'm4', 'ssh_host': 'new-host', 'identity': 'a'*64, 'home': '/Users/a'}
        self.runner = AsyncMock(return_value={**self.data, 'node_id': None})
        self.provision = Provisioner(self.registry, runner=self.runner)

    async def test_grant_only_device_uses_signed_proof_and_preserves_access_on_retry_and_restore(self):
        configs = []
        class Connection:
            def __init__(inner, path):
                configs.append(json.loads(Path(path).read_text()))
            async def call(inner, method):
                self.assertEqual(method, 'node.info')
                return {'node_id': 'work-mac'}
            async def close(inner): pass
        with patch('src.node_agent.provision.NodeConnection', Connection):
            for _ in range(2):
                node = await self.provision.reconnect(self.data, 'b'*32)
        self.assertFalse(node['registered'])
        self.assertIsNone(node['workspace_root'])
        self.assertEqual(node['name'], 'm4')
        self.assertEqual(node['identity'], self.data['identity'])
        self.assertEqual(node['ssh_host'], 'new-host')
        saved = json.loads(self.path.read_text())
        self.assertEqual(saved['projects'], self.original['projects'])
        self.assertEqual(saved['ssh_command'][-2:], ['new-host', 'existing bridge command'])
        self.assertEqual(configs[0]['ssh_command'], saved['ssh_command'])
        self.assertEqual(configs[0]['projects'], self.original['projects'])
        self.assertEqual([call.args[1] for call in self.runner.await_args_list],
            [{'action': 'inspect', 'workspace_root': None}]*2)
        self.assertEqual(list(self.root.glob('.node-connection-*')), [])
        self.registry.remove('work-mac')
        self.registry.restore('work-mac')
        self.assertEqual(self.registry.get('work-mac')['ssh_host'], 'new-host')
        self.runner.reset_mock()
        with self.assertRaises(NodeProvisionError):
            await self.provision.reconnect({**self.data, 'identity': 'b'*64}, 'b'*32)
        self.runner.assert_not_awaited()

    async def test_wrong_or_offline_agent_cannot_replace_a_saved_connection(self):
        grant_before, registry_before = self.path.read_bytes(), self.registry.path.read_bytes()
        connection = AsyncMock()
        connection.call.return_value = {'node_id': 'another-device'}
        with patch('src.node_agent.provision.NodeConnection', return_value=connection):
            with self.assertRaises(NodeProvisionError):
                await self.provision.reconnect(self.data, 'b'*32)
            connection.close.assert_awaited_once()
            connection.call.side_effect = NodeUnavailable('new-host')
            with self.assertRaises(NodeUnavailable):
                await self.provision.reconnect(self.data, 'b'*32)
        self.assertEqual(self.path.read_bytes(), grant_before)
        self.assertEqual(self.registry.path.read_bytes(), registry_before)

    async def test_registered_device_with_no_projects_can_change_connection_read_only(self):
        self.path.unlink()
        node = {**self.data, 'ssh_host': 'old-host', 'workspace_root': '/Users/a/workspace', 'registered': True}
        self.registry.put(node)
        health = {'node_id': 'work-mac', 'identity': 'a'*64, 'home': '/Users/a',
                  'workspace_root': '/Users/a/workspace', 'ready': {'node_id': 'work-mac'}}
        self.runner.side_effect = [{**self.data, 'node_id': 'work-mac'}, health]
        result = await self.provision.reconnect({**self.data, 'workspace_root': '/do/not/change'}, 'b'*32)
        self.assertEqual(result['ssh_host'], 'new-host')
        self.assertEqual(result['workspace_root'], node['workspace_root'])
        self.assertEqual([call.args[1]['action'] for call in self.runner.await_args_list], ['inspect', 'health'])
        self.assertEqual(self.runner.await_args.args[0], 'new-host')


class EnrollmentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.enrollment = Enrollment(self.root/'keys')
        self.operation = 'c'*32

    async def test_only_public_key_is_shown_and_authorization_command_is_idempotent(self):
        public = await self.enrollment.public_key(self.operation)
        instruction = authorize_command(public)
        self.assertNotIn('PRIVATE KEY', instruction)
        self.assertTrue(public.startswith('ssh-ed25519 '))
        args = shlex.split(instruction)
        self.assertEqual(args[:2], ['python3','-c'])
        home = self.root/'device'
        home.mkdir()
        with patch('pathlib.Path.home',return_value=home), redirect_stdout(StringIO()):
            exec(args[2])
            exec(args[2])
        authorized = home/'.ssh/authorized_keys'
        self.assertEqual(authorized.read_text().splitlines(), [public])
        self.assertEqual(authorized.stat().st_mode & 0o077,0)

    async def test_host_fingerprint_matches_openssh_and_is_not_trusted_before_user_confirmation(self):
        public = await self.enrollment.public_key(self.operation)
        connection = self.enrollment.connection(self.operation,'user','192.0.2.1',2222)
        key_type,key,*_ = public.split()
        with patch('src.node_agent.connection.command',AsyncMock(return_value='192.0.2.1 '+key_type+' '+key)):
            scanned = await self.enrollment.scan(connection)
        expected = subprocess.check_output(['ssh-keygen','-lf',str(self.enrollment.directory(self.operation)/'identity.pub')],text=True).split()[1]
        self.assertEqual(scanned['fingerprints'],[expected])
        self.assertFalse(Path(connection['known_hosts']).exists())
        self.enrollment.trust(connection,scanned['host_keys'])
        self.assertTrue(Path(connection['known_hosts']).read_text().startswith('[192.0.2.1]:2222 '))
        args = ssh_argv(connection)
        self.assertIn('StrictHostKeyChecking=yes',args)
        self.assertIn('IdentitiesOnly=yes',args)

    async def test_interrupted_public_key_generation_recovers_the_existing_private_identity(self):
        public = await self.enrollment.public_key(self.operation)
        path = self.enrollment.directory(self.operation)/'identity'
        before = path.read_bytes()
        path.with_suffix('.pub').unlink()
        recovered = await self.enrollment.public_key(self.operation)
        self.assertEqual(public.split()[:2],recovered.split()[:2])
        self.assertEqual(path.read_bytes(),before)

    def test_shell_fragments_and_invalid_ports_are_rejected_before_spawning(self):
        for host in ['host;id','host --option','-p','user@host','host\nother']:
            with self.subTest(host=host), self.assertRaises(ValueError):ssh_argv(host)
        for port in [0,65536,True,'22']:
            with self.subTest(port=port),self.assertRaises(ValueError):
                self.enrollment.connection(self.operation,'user','host',port)
