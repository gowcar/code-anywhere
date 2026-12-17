"""Execution-mode authorization, real commands and owner-only administration."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from src.node_agent import bootstrap
from src.node_agent.daemon import NodeDaemon
from src.node_agent.errors import NodeProvisionError, NodeUnavailable
from src.node_agent.policy import execution_grant, grant, signed
from src.node_agent.provision import Provisioner
from src.node_agent.registry import NodeRegistry, private_json


class ExecutionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / 'project'; self.project.mkdir()
        self.outside = self.root / 'outside'; self.outside.write_text('outside-fixture')
        self.path = self.root / 'config.json'
        self.value = {'enabled': True, 'secret': 's' * 48, 'roots': [str(self.project)],
                      'capabilities': ['node.info', 'fs.read', 'fs.write', 'shell.run']}
        self.doc = {'node_id': 'test-node', 'projects': {'project': self.value}}
        self.save()
        self.node = NodeDaemon(self.path, self.root / 'state')

    def save(self):
        private_json(self.path, self.doc)

    async def asyncTearDown(self):
        for task in list(self.node.tasks.values()): task.cancel()
        await asyncio.gather(*list(self.node.tasks.values()), return_exceptions=True)
        self.node.db.close(); self.node.lock.close(); self.tmp.cleanup()

    async def call(self, method, params=None):
        return await self.node.request(signed('project', method, params or {}, self.value['secret']))

    def full(self, revision=1):
        self.doc.update(execution_mode='trusted_full', execution_revision=revision); self.save()

    async def test_default_is_isolated_and_model_cannot_choose_full(self):
        self.assertEqual((await self.call('node.info'))['execution_mode'], 'project')
        with self.assertRaises(PermissionError):
            await self.call('fs.read', {'path': str(self.outside), 'execution_mode': 'trusted_full'})
        with patch('src.node_agent.daemon.platform.system', return_value='Linux'):
            with self.assertRaises(PermissionError):
                await self.call('shell.start', {'command': 'true', 'execution_mode': 'trusted_full'})
        self.value['execution_mode'] = 'trusted_full'; self.save()
        self.assertEqual(execution_grant(self.doc, grant(self.doc, 'project'))['execution_mode'], 'project')

    async def test_full_file_io_is_account_scoped_but_memory_keeps_project_identity(self):
        self.full()
        self.assertEqual((await self.call('fs.read', {'path': str(self.outside)}))['content'], 'outside-fixture')
        await self.call('fs.write', {'path': str(self.outside), 'content': 'changed'})
        self.assertEqual(self.outside.read_text(), 'changed')
        with self.assertRaises(PermissionError):
            await self.call('memory.read', {'root': str(self.root), 'action': 'search'})
        self.doc['execution_mode'] = 'project'; self.save()
        with self.assertRaises(PermissionError):
            await self.call('fs.read', {'path': str(self.outside)})

    async def test_actual_full_command_reads_dependencies_and_inherits_agent_environment(self):
        self.full()
        with patch.dict(os.environ, {'CA_EXECUTION_FIXTURE': 'inherited', 'SSH_AUTH_SOCK': '/fixture/agent.sock'}):
            result = await self.call('shell.start', {'cwd': str(self.root),
                'command': 'cat ' + shlex.quote(str(self.outside)) + '; printf " %s %s" "$CA_EXECUTION_FIXTURE" "$SSH_AUTH_SOCK"'})
            await self.node.tasks[result['job_id']]
        status = await self.call('job.status', {'job_id': result['job_id']})
        self.assertEqual(status['status'], 'completed')
        self.assertEqual(''.join(c['text'] for c in status['chunks']), 'outside-fixture inherited /fixture/agent.sock')

    async def test_full_preserves_disabled_project_and_capabilities(self):
        self.full(); self.value['capabilities'].remove('shell.run'); self.save()
        with self.assertRaises(PermissionError):
            await self.call('shell.start', {'command': 'true'})
        self.value['enabled'] = False; self.save()
        with self.assertRaises(PermissionError): await self.call('node.info')

    async def test_restricting_full_stops_a_real_running_process(self):
        self.full()
        started = await self.call('shell.start', {'command': 'sleep 30'})
        task = self.node.tasks[started['job_id']]
        await asyncio.sleep(.05)
        process = self.node.processes[started['job_id']]
        self.doc.update(execution_mode='project', execution_revision=2); self.save()
        await asyncio.wait_for(task, 3)
        self.assertIsNotNone(process.returncode)
        self.assertEqual(self.node.status(started['job_id'])['status'], 'failed')

    async def test_quick_reenable_does_not_preserve_old_full_jobs(self):
        self.full()
        started = await self.call('shell.start', {'command': 'sleep 30'})
        task = self.node.tasks[started['job_id']]
        await asyncio.sleep(.05)
        self.full(revision=3)
        await asyncio.wait_for(task, 3)
        self.assertEqual(self.node.status(started['job_id'])['status'], 'failed')

    async def test_full_does_not_expose_owner_administration_as_a_model_tool(self):
        self.full()
        with self.assertRaises(ValueError):
            await self.call('execution', {'execution_mode': 'trusted_full'})


class ExecutionAdministrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.path = self.home / '.config/code-anywhere/node-agent.json'
        self.doc = {'node_id': 'test-node', 'projects': {'p': {'enabled': True, 'secret': 'x'*48,
                    'roots': [str(self.home/'workspace/p')], 'capabilities': ['node.info']}}}
        private_json(self.path, self.doc)
        self.request = {'action': 'execution', 'node_id': 'test-node', 'identity': 'a'*64,
            'home': str(self.home), 'execution_mode': 'trusted_full', 'expected_mode': 'project',
            'expected_revision': 0, 'operation_id': 'b'*32, 'revision': 'c'*24,
            'files': {'src/__init__.py': {'data': '', 'sha256': hashlib.sha256(b'').hexdigest()}}}
        for target, value in [('Path.home', self.home), ('identity', 'a'*64)]:
            p = patch('src.node_agent.bootstrap.'+target, return_value=value)
            p.start(); self.addCleanup(p.stop)

    def health(self):
        doc = json.loads(self.path.read_text())
        return {'node_id': 'test-node', 'features': ['execution-mode-v1'],
                'execution_mode': doc.get('execution_mode', 'project'),
                'execution_revision': doc.get('execution_revision', 0)}

    def test_hot_configuration_preserves_grants_and_needs_no_workspace_or_restart(self):
        with patch.object(bootstrap, 'health', side_effect=self.health), patch.object(bootstrap, 'service') as service:
            one = bootstrap.handle(self.request)
            two = bootstrap.handle(self.request)
            service.assert_not_called()
        self.assertEqual(one['execution_revision'], 1)
        self.assertEqual(two['execution_revision'], 1)
        saved = json.loads(self.path.read_text())
        self.assertEqual(saved['projects'], self.doc['projects'])
        self.assertNotIn('workspace_root', saved)
        self.assertFalse((self.home/'workspace').exists())

    def test_stale_confirmation_never_overwrites_current_mode(self):
        with patch.object(bootstrap, 'health', side_effect=self.health):
            bootstrap.handle(self.request)
            before = self.path.read_bytes()
            with self.assertRaises(bootstrap.Failure) as error:
                bootstrap.handle({**self.request, 'operation_id': 'd'*32})
        self.assertEqual(error.exception.code, 'stale_execution')
        self.assertEqual(self.path.read_bytes(), before)

    def test_saving_the_current_mode_does_not_revoke_existing_full_jobs(self):
        with patch.object(bootstrap, 'health', side_effect=self.health):
            bootstrap.handle(self.request)
            result=bootstrap.handle({**self.request,'operation_id':'d'*32,
                'expected_mode':'trusted_full','expected_revision':1})
        self.assertEqual(result['execution_revision'],1)

    def test_old_agent_busy_rejects_upgrade_without_config_expansion(self):
        before = self.path.read_bytes()
        with patch.object(bootstrap, 'health', return_value={'node_id': 'test-node'}), \
             patch.object(bootstrap, 'idle', side_effect=bootstrap.Failure('busy')), \
             patch.object(bootstrap, 'service') as service:
            with self.assertRaises(bootstrap.Failure) as error: bootstrap.handle(self.request)
        self.assertEqual(error.exception.code, 'busy')
        service.assert_not_called(); self.assertEqual(self.path.read_bytes(), before)

    def test_old_agent_upgrade_is_verified_before_full_is_saved(self):
        count = 0
        def health():
            nonlocal count
            count += 1
            return {'node_id': 'test-node'} if count == 1 else self.health()
        with patch.object(bootstrap, 'health', side_effect=health), \
             patch.object(bootstrap, 'service', return_value={'features': ['execution-mode-v1']}) as service:
            result = bootstrap.handle(self.request)
        service.assert_called_once()
        self.assertTrue(result['agent_upgraded'])
        self.assertEqual(result['execution_mode'], 'trusted_full')

    def test_other_device_cannot_be_reconfigured(self):
        before = self.path.read_bytes()
        with self.assertRaises(bootstrap.Failure): bootstrap.handle({**self.request, 'identity': 'e'*64})
        self.assertEqual(self.path.read_bytes(), before)


class ExecutionProvisionerTests(unittest.IsolatedAsyncioTestCase):
    async def test_both_local_projects_sync_only_after_verified_remote_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = NodeRegistry(Path(directory)/'registry.json')
            paths = []
            for project, node in [('one','m4'),('two','m4'),('other','other-mac')]:
                p=registry.grants/(project+'.json'); paths.append(p)
                private_json(p, {'node_id':node,'project_id':project,'ssh_command':['ssh','m4','bridge'],
                    'projects':{project:{'enabled':True,'secret':'s'*48,'roots':['/project/'+project],'capabilities':['node.info']}}})
            other=paths[-1].read_bytes()
            context=Path(directory)/'context';context.mkdir()
            native_config={'model':'keep/provider','mcp':{'servers':{
                'node':{'command':['python3','-m','src.node_agent','mcp','--config',str(paths[0])],
                        'environment':{'PYTHONPATH':'old-release','KEEP':'yes'}},
                'other':{'command':['other'],'environment':{'PYTHONPATH':'untouched'}}}}}
            private_json(context/'opencode.json',native_config)
            state=Path(directory)/'threads.sqlite3'
            with sqlite3.connect(state) as db:
                db.execute('CREATE TABLE logical_threads(directory TEXT)')
                db.execute('INSERT INTO logical_threads VALUES(?)',(str(context),))
            thread_config=Path(directory)/'threads.json';private_json(thread_config,{'state':str(state)})
            private_json(Path(directory)/'projects.json',{'threads_config':str(thread_config)})
            runner=AsyncMock(return_value={'node_id':'m4','execution_mode':'trusted_full','execution_revision':1,
                'ready':{'execution_mode':'trusted_full'}})
            provisioner=Provisioner(registry,runner=runner)
            provisioner.inspect=AsyncMock(return_value={'node_id':'m4','identity':'a'*64,'home':'/Users/a'})
            provisioner.verify_existing_connection=AsyncMock()
            data={'id':'m4','execution_mode':'trusted_full','expected_mode':'project','expected_revision':0}
            node=await provisioner.set_execution(data,'b'*32)
            self.assertEqual(node['execution_mode'],'trusted_full')
            self.assertEqual(paths[-1].read_bytes(),other)
            refreshed=json.loads((context/'opencode.json').read_text())
            self.assertNotEqual(refreshed['mcp']['servers']['node']['environment']['PYTHONPATH'],'old-release')
            self.assertEqual(refreshed['model'],native_config['model'])
            self.assertEqual(refreshed['mcp']['servers']['node']['environment']['KEEP'],'yes')
            self.assertEqual(refreshed['mcp']['servers']['other'],native_config['mcp']['servers']['other'])
            for p in paths[:2]:
                doc=json.loads(p.read_text());self.assertEqual(doc['execution_mode'],'trusted_full')
                self.assertEqual(doc['projects'][doc['project_id']]['roots'],['/project/'+doc['project_id']])
            before={p:p.read_bytes() for p in paths}
            runner.side_effect=NodeUnavailable('m4',uncertain=True)
            with self.assertRaises(NodeUnavailable):await provisioner.set_execution(data,'c'*32)
            self.assertEqual(before,{p:p.read_bytes() for p in paths})


class ProvisioningShellTests(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(shutil.which('fish'), 'fish is needed for the actual remote-shell regression')
    async def test_real_fish_preserves_python_source_escapes_in_ssh_bootstrap(self):
        source = r'''import json,sys
request=json.load(sys.stdin)
def quoted(value):
    return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"') + '"'
print(json.dumps({'ok':True,'data':{'quoted':quoted('a\\b"c'),'action':request['action']}}))
'''
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'bootstrap.py';path.write_text(source)
            # The previous POSIX quoting really breaks under the user's shell.
            command=shlex.join(['python3','-c',source])
            old=await asyncio.create_subprocess_exec(shutil.which('fish'),'-c',command,
                stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
            _,error=await old.communicate(b'{"action":"inspect"}')
            self.assertNotEqual(old.returncode,0);self.assertIn(b'SyntaxError',error)
            with patch.object(bootstrap,'__file__',str(path)), \
                 patch('src.node_agent.provision.ssh_argv',return_value=[shutil.which('fish'),'-c']):
                result=await Provisioner.ssh('fixture',{'action':'inspect'})
        self.assertEqual(result,{'quoted':json.dumps('a\\b"c'),'action':'inspect'})
