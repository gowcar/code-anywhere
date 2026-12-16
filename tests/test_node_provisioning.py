import asyncio
import copy
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from src.node_agent import bootstrap
from src.node_agent.errors import NodeProvisionError, NodeUnavailable
from src.node_agent.provision import Provisioner
from src.node_agent.registry import NodeRegistry, private_json
from src.node_agent.proxy import NodeConnection


class ProvisioningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / 'remote'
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
            registry.put(node)
            runner = AsyncMock(side_effect=NodeProvisionError('exists'))
            provision = Provisioner(registry,runner=runner)
            operation = 'd'*32
            with self.assertRaises(NodeProvisionError):
                await provision.create_project('work-mac','existing',operation)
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
