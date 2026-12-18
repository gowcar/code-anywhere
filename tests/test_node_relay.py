"""Real HTTP + Unix socket execution, identity, replay, outages and global access."""
import asyncio
import contextlib
import json
import io
from pathlib import Path
import plistlib
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aiohttp import ClientSession, web

from src.node_agent import link
from src.node_agent.account import AccountNodes, build_mcp
from src.node_agent.daemon import NodeDaemon
from src.node_agent.errors import NodeUnavailable
from src.node_agent.link_installer import installer_source
from src.node_agent.policy import signed
from src.node_agent.proxy import NodeConnection
from src.node_agent.registry import NodeRegistry, private_json
from src.node_agent.relay import NodeRelay, add_routes


class NodeRelayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.grants = self.root / 'grants'
        self.grants.mkdir()
        self.project = self.root / 'project'
        self.project.mkdir()
        self.value = {'enabled': True, 'secret': 'device-test-key-' * 5, 'roots': [str(self.project)],
                      'capabilities': ['node.info', 'fs.read', 'fs.write', 'shell.run']}
        self.doc = {'node_id': 'test-mac', 'execution_mode': 'trusted_full', 'execution_revision': 1,
                    'project_id': 'test-project', 'projects': {'test-project': self.value},
                    'ssh_command': ['must-not-run-ssh']}
        self.config = self.root / 'node.json'
        private_json(self.config, self.doc)
        self.proxy = self.grants / 'project.json'
        private_json(self.proxy, self.doc)
        self.node = NodeDaemon(self.config, self.root / 'executor')
        self.sock = str(self.root / 'node.sock')
        self.daemon = asyncio.create_task(self.node.serve(self.sock))
        for _ in range(100):
            if Path(self.sock).exists():
                break
            await asyncio.sleep(.01)
        self.relay = NodeRelay(self.grants, self.root / 'relay.sqlite3', poll_seconds=.1, call_seconds=.8)
        self.app = web.Application(client_max_size=2 * 1024 * 1024)
        add_routes(self.app, relay=self.relay)
        self.runner = web.AppRunner(self.app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, '127.0.0.1', 0)
        await site.start()
        self.url = 'http://127.0.0.1:' + str(site._server.sockets[0].getsockname()[1])
        self.doc['relay_url'] = self.url + '/agent/nodes/rpc'
        private_json(self.proxy, self.doc)
        self.connection = NodeConnection(self.proxy)
        self.agent = None
        self.http = ClientSession()

    async def asyncTearDown(self):
        if self.agent:
            self.agent.cancel()
            await asyncio.gather(self.agent, return_exceptions=True)
        await self.connection.close()
        self.daemon.cancel()
        await asyncio.gather(self.daemon, return_exceptions=True)
        for task in self.node.tasks.values():
            task.cancel()
        await asyncio.gather(*self.node.tasks.values(), return_exceptions=True)
        self.node.db.close()
        self.node.lock.close()
        await self.http.close()
        await self.runner.cleanup()
        self.tmp.cleanup()

    async def connect(self):
        self.agent = asyncio.create_task(link.run(self.config, self.sock, self.url + '/agent/nodes/poll', retry_base=.01))
        for _ in range(100):
            if 'test-mac' in self.relay.seen:
                return
            await asyncio.sleep(.01)
        self.fail('outbound connection did not arrive')

    async def test_outbound_executes_actual_signed_file_rpc_without_ssh(self):
        await self.connect()
        with patch('asyncio.create_subprocess_exec', side_effect=AssertionError('SSH must not run')):
            ready = await self.connection.call('node.info')
            self.assertEqual(ready['node_id'], 'test-mac')
            self.assertEqual(ready['execution_mode'], 'trusted_full')
            path = str(self.project / 'through-agent.txt')
            await self.connection.call('fs.write', {'path': path, 'content': 'real outbound node'})
            read = await self.connection.call('fs.read', {'path': path})
            self.assertEqual(read['content'], 'real outbound node')

    async def test_single_daemon_owns_executor_and_outbound_connection(self):
        self.daemon.cancel()
        await asyncio.gather(self.daemon, return_exceptions=True)
        self.doc['outbound_urls'] = [self.url + '/agent/nodes/poll']
        private_json(self.config, self.doc)
        self.node = NodeDaemon(self.config, self.root / 'executor')
        with patch('asyncio.create_subprocess_exec', side_effect=AssertionError('No second service')):
            self.daemon = asyncio.create_task(self.node.serve(self.sock))
            for _ in range(100):
                if 'test-mac' in self.relay.seen:
                    break
                await asyncio.sleep(.01)
            ready = await self.connection.call('node.info')
            self.assertEqual(ready['node_id'], 'test-mac')
            await self.connection.call('fs.write', {'path': str(self.project / 'single'), 'content': 'one agent'})
            self.assertEqual((await self.connection.call('fs.read', {'path': str(self.project / 'single')}))['content'], 'one agent')
        self.assertEqual(json.loads((self.root / 'executor/connection.json').read_text())['state'], 'connected')

    async def test_endpoint_fallback_and_return_to_internal_use_real_http(self):
        available = False
        async def internal(request):
            if not available:
                return web.json_response({'error': 'temporarily unavailable'}, status=503)
            return await self.relay.poll(request)
        app = web.Application()
        app.router.add_post('/poll', internal)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, '127.0.0.1', 0)
        await site.start()
        primary = 'http://127.0.0.1:' + str(site._server.sockets[0].getsockname()[1]) + '/poll'
        self.doc['outbound_urls'] = [primary, self.url + '/agent/nodes/poll']
        private_json(self.config, self.doc)
        state = {}
        self.agent = asyncio.create_task(link.run(self.config, self.sock, status=state,
                                                   retry_base=.01, prefer_seconds=.15))
        try:
            for _ in range(100):
                if state.get('state') == 'connected':
                    break
                await asyncio.sleep(.01)
            self.assertEqual(state['endpoint'], self.url + '/agent/nodes/poll')
            self.assertEqual((await self.connection.call('node.info'))['node_id'], 'test-mac')
            available = True
            for _ in range(100):
                if state.get('state') == 'connected' and state.get('endpoint') == primary:
                    break
                await asyncio.sleep(.01)
            self.assertEqual(state['endpoint'], primary)
            self.assertEqual((await self.connection.call('node.info'))['node_id'], 'test-mac')
        finally:
            self.agent.cancel()
            await asyncio.gather(self.agent, return_exceptions=True)
            self.agent = None
            await runner.cleanup()

    async def test_failure_status_contains_reason_without_request_or_secret(self):
        status = {}
        state = self.root / 'connection.json'
        self.agent = asyncio.create_task(link.run(self.config, self.sock, self.url + '/missing',
            status=status, state_path=state, retry_base=.01))
        for _ in range(100):
            if state.exists():
                break
            await asyncio.sleep(.01)
        saved = json.loads(state.read_text())
        self.assertEqual(saved['state'], 'reconnecting')
        self.assertEqual(saved['reason'], 'http_404')
        self.assertNotIn(self.value['secret'], state.read_text())
        self.assertEqual(state.stat().st_mode & 0o077, 0)

    async def test_forged_expired_and_replayed_poll_cannot_claim_device(self):
        valid = link.envelope(self.doc, 'test-project')
        for body in [{**valid, 'node_id': 'other-mac'}, {**valid, 'time': 1}, {**valid, 'reply': {'id': 'forged', 'result': 1}}]:
            async with self.http.post(self.url + '/agent/nodes/poll', json=body) as response:
                self.assertEqual(response.status, 403)
        async with self.http.post(self.url + '/agent/nodes/poll', json=valid) as response:
            self.assertEqual(response.status, 200)
        async with self.http.post(self.url + '/agent/nodes/poll', json=valid) as response:
            self.assertEqual(response.status, 403)
        self.assertNotIn('other-mac', self.relay.seen)

    async def test_offline_write_is_not_queued_and_has_no_uncertain_side_effect(self):
        with self.assertRaises(NodeUnavailable) as raised:
            await self.connection.call('fs.write', {'path': str(self.project / 'no'), 'content': 'no'})
        self.assertFalse(raised.exception.uncertain)
        self.assertFalse((self.project / 'no').exists())
        self.assertFalse(self.relay.pending)

    async def test_rpc_replay_cannot_run_again_and_disabled_grant_is_immediate(self):
        await self.connect()
        request = signed('test-project', 'node.info', {}, self.value['secret'])
        body = {'node_id': 'test-mac', 'request': request}
        async with self.http.post(self.url + '/agent/nodes/rpc', json=body) as response:
            self.assertEqual(response.status, 200)
        async with self.http.post(self.url + '/agent/nodes/rpc', json=body) as response:
            self.assertEqual(response.status, 403)
        self.doc['projects']['test-project']['enabled'] = False
        private_json(self.proxy, self.doc)
        with self.assertRaises(PermissionError):
            await self.connection.call('node.info')

    async def test_dispatched_timeout_is_uncertain_and_never_resent(self):
        # Claim one poll without a worker, then take a command without replying.
        poll = link.envelope(self.doc, 'test-project')
        waiting = asyncio.create_task(self.http.post(self.url + '/agent/nodes/poll', json=poll))
        await asyncio.sleep(.02)
        message = signed('test-project', 'fs.write', {'path': str(self.project / 'x'), 'content': 'x'}, self.value['secret'])
        task = asyncio.create_task(self.http.post(self.url + '/agent/nodes/rpc', json={'node_id': 'test-mac', 'request': message}))
        response = await waiting
        self.assertEqual((await response.json())['request']['id'], message['id'])
        response.release()
        result = await task
        self.assertEqual(result.status, 504)
        self.assertTrue((await result.json())['dispatched'])
        result.release()
        self.assertFalse(self.relay.pending)
        async with self.http.post(self.url + '/agent/nodes/poll', json=link.envelope(self.doc, 'test-project')) as response:
            self.assertIsNone((await response.json())['request'])

    async def test_global_tools_require_owner_full_current_revision_and_keep_secrets_private(self):
        registry = NodeRegistry(self.root / 'registry.json', self.grants)
        private_json(registry.path, {'version': 1, 'nodes': {}, 'labels': {'test-mac': 'm4'},
            'execution_settings': {'test-mac': {'execution_mode': 'trusted_full', 'execution_revision': 1}}})
        account = AccountNodes(registry)
        await self.connect()
        tools = build_mcp(account)
        result = await tools.tools['list_nodes']['fn']()
        self.assertEqual(result['nodes'][0]['name'], 'm4')
        self.assertNotIn(self.value['secret'], json.dumps(result))
        ready = await tools.tools['node_info']['fn']('test-mac')
        self.assertEqual(ready['execution_mode'], 'trusted_full')
        registry.save_execution('test-mac', 'project', 2)
        with self.assertRaises(PermissionError):
            await account.call('test-mac', 'fs.read', {'path': str(self.project / 'x')})

    async def test_installer_is_code_only_and_preserves_executor_service(self):
        source = installer_source()
        compile(source, '<node-link-installer>', 'exec')
        self.assertNotIn(self.value['secret'], source)
        home = self.root / 'install-home'
        config = home / '.config/code-anywhere/node-agent.json'
        private_json(config, self.doc)
        original = home / 'Library/LaunchAgents/im.sxf.code-anywhere.node-agent.plist'
        original.parent.mkdir(parents=True)
        original.write_text('existing executor service')
        class Socket:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def settimeout(self, value): pass
            def connect(self, path): pass
            def sendall(self, value): self.ident = json.loads(value)['id']
            def makefile(self, mode):
                return io.BytesIO(json.dumps({'id': self.ident, 'result': {'node_id': 'test-mac'}}).encode())
        with patch('pathlib.Path.home', return_value=home), patch('sys.platform', 'darwin'), \
                patch('sys.argv', ['install', '--node', 'test-mac', '--url', 'https://nodes.example/ca/node-agent/poll']), \
                patch('socket.socket', return_value=Socket()), \
                patch('subprocess.run', side_effect=[SimpleNamespace(returncode=1), SimpleNamespace(returncode=0)]) as run, \
                contextlib.redirect_stdout(io.StringIO()):
            exec(compile(source, '<node-link-installer>', 'exec'), {})
        self.assertEqual(json.loads(config.read_text()), self.doc)
        self.assertEqual(original.read_text(), 'existing executor service')
        installed = plistlib.loads((original.parent / 'im.sxf.code-anywhere.node-link.plist').read_bytes())
        self.assertTrue(installed['KeepAlive'])
        self.assertEqual(run.call_args_list[-1].args[0][0:2], ['launchctl', 'bootstrap'])
        self.assertNotIn('im.sxf.code-anywhere.node-agent', repr(run.call_args_list))
