import asyncio
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from src import browser_pool as pool
from src.native_browser import BrowserPeer, NativeBrowser


class NativeBrowserTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        cli = self.root / 'node_modules/@playwright/mcp/cli.js'
        cli.parent.mkdir(parents=True)
        cli.touch()
        self.environment = patch.dict('os.environ', {'PLAYWRIGHT_MCP_DIR': str(self.root)})
        self.environment.start()
        self.base = patch.object(pool, 'BASE', self.root / 'output')
        self.base.start()
        self.browser = NativeBrowser()
        self.a = {'session_id': 'opencode:thread-a', 'cwd': '/project', 'label': 'project A'}
        self.b = {**self.a, 'session_id': 'opencode:thread-b', 'label': 'project B'}

    async def asyncTearDown(self):
        await self.browser.close()
        for source in [self.a, self.b]:
            pool._native_owners.pop(pool.session_client(source['session_id']), None)
        self.base.stop()
        self.environment.stop()
        self.tmp.cleanup()

    async def test_distinct_threads_in_same_project_have_independent_peers_and_rotation_reuses_peer(self):
        with patch.object(BrowserPeer, 'call', AsyncMock(return_value={'content': []})):
            await self.browser.call(self.a, 'browser_snapshot', {}, topic=42)
            await self.browser.call(self.b, 'browser_snapshot', {}, topic=43)
            a = self.browser.peers[pool.session_client(self.a['session_id'])]
            b = self.browser.peers[pool.session_client(self.b['session_id'])]
            self.assertIsNot(a, b)
            await self.browser.call({**self.a, 'native_session_id': 'ses_next'}, 'browser_snapshot', {}, topic=42)
            self.assertIs(self.browser.peers[pool.session_client(self.a['session_id'])], a)
            self.assertEqual(pool._native_owners[pool.session_client(self.a['session_id'])]['topic'], 42)
            self.assertEqual(len(self.browser.peers), 2)

    async def test_unknown_tool_and_cross_thread_takeover_are_refused(self):
        with self.assertRaises(ValueError):
            await self.browser.call(self.a, 'browser_close', {})
        pool._help['native-test'] = {'client': pool.session_client(self.b['session_id']), 'status': 'waiting'}
        try:
            with self.assertRaises(PermissionError):
                self.browser.help_status(self.a, 'native-test')
        finally:
            pool._help.pop('native-test')

    async def test_browser_actions_are_blocked_during_human_control(self):
        client = pool.session_client(self.a['session_id'])
        pool._leases[1] = {'client': client}
        pool.gate(1).clear()
        try:
            with patch.object(BrowserPeer, 'call', AsyncMock()) as call:
                result = await self.browser.call(self.a, 'browser_click', {'ref': 'e1'})
                self.assertTrue(result['isError'])
                call.assert_not_awaited()
        finally:
            pool._leases.pop(1, None)
            pool.gate(1).set()

    async def test_unknown_action_outcome_is_not_replayed(self):
        script = self.root / 'peer.py'
        count = self.root / 'calls'
        script.write_text('''import sys,json
from pathlib import Path
for raw in sys.stdin:
 d=json.loads(raw); method=d['method']
 if method=='notifications/initialized':continue
 if method=='initialize':result={}
 elif method=='tools/list':result={'tools':[{'name':'browser_click'}]}
 else:
  Path(sys.argv[1]).write_text('one execution')
  break
 print(json.dumps({'jsonrpc':'2.0','id':d['id'],'result':result}),flush=True)
''')
        peer = BrowserPeer([sys.executable, str(script), str(count)])
        with self.assertRaisesRegex(RuntimeError, 'disconnected'):
            await peer.call('browser_click', {'ref': 'e1'})
        self.assertEqual(count.read_text(), 'one execution')
        self.assertIsNone(peer.process)

    async def test_cold_browser_can_take_more_than_twenty_seconds_to_become_ready(self):
        with patch.object(pool, '_version', AsyncMock(side_effect=[None] * 105 + [{'Browser': 'Chrome'}])), \
                patch.object(pool, '_resource_check', AsyncMock(return_value=(True, ''))), \
                patch.object(pool, '_run', AsyncMock(return_value=(0, ''))), \
                patch.object(pool, 'import_identity', AsyncMock()), \
                patch.object(pool, 'chrome_binary', return_value='/chrome'), \
                patch.object(pool.asyncio, 'sleep', AsyncMock()):
            await pool.start_slot(1)
            pool.import_identity.assert_awaited_once_with(1)
            self.assertGreater(pool._last_used[1], 0)

    async def test_cdp_handshake_without_websocket_still_schedules_release(self):
        with patch.object(pool, 'acquire', AsyncMock(return_value=1)), \
                patch.object(pool, '_version', AsyncMock(return_value={'webSocketDebuggerUrl':'ws://127.0.0.1:9321/devtools/browser/test'})), \
                patch.object(pool, '_schedule_release') as release:
            response=await pool.handle_version(SimpleNamespace(match_info={'client':'native-test'},host='127.0.0.1:5000'))
            self.assertEqual(response.status,200)
            release.assert_called_once_with(1,'native-test')

    async def test_native_help_uses_thread_topic_and_never_another_project_session(self):
        client = pool.session_client(self.a['session_id'])
        pool._leases[1] = {'client': client, 'session_id': self.a['session_id'], 'cwd': '/project',
                           'topic': 42, 'conns': 1, 'notify': AsyncMock()}
        try:
            self.assertNotIn('notify', json.loads(json.dumps(pool.status()))['leases']['1'])
            with patch.object(pool, 'help_available', return_value=True), \
                    patch('src.api_server._bot', AsyncMock()), \
                    patch('src.projects.get_topic', return_value=999), \
                    patch.object(pool, '_start_item', AsyncMock(return_value=('help123', {}))) as start:
                result = await pool.request_help(self.a['session_id'], '请登录')
                self.assertEqual(result['status'], 'waiting')
                self.assertEqual(start.await_args.args[:3], ('help', 1, 42))
                pool._leases[1]['topic'] = None
                self.assertEqual((await pool.request_help(self.a['session_id'], '请登录'))['status'], 'unavailable')
                self.assertEqual(start.await_count, 1)
        finally:
            pool._leases.pop(1, None)

    async def test_human_completion_notifies_native_thread_not_legacy_cli(self):
        notify = AsyncMock()
        pool._help['native-test'] = {'slot': 1, 'kind': 'help', 'status': 'waiting', 'reason': '登录',
                                    'session_id': self.a['session_id'], 'native_notify': notify, 'procs': []}
        try:
            with patch.object(pool, 'export_identity', AsyncMock()), patch('src.api_server._bot', None), \
                    patch('src.agent_sessions.send_message', AsyncMock()) as legacy:
                await pool.finish_help('native-test', 'done')
                notify.assert_awaited_once()
                legacy.assert_not_awaited()
                self.assertTrue(pool.gate(1).is_set())
        finally:
            pool._help.pop('native-test')
