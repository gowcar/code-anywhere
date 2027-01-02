import copy
from contextlib import asynccontextmanager
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from src.opencode.store import Store
from src.opencode.thread_client import ThreadClient
from src.opencode.thread_store import ThreadStore, conversation_url
from src.opencode.topic_sync import TopicSync
from tests.test_opencode_thread_runtime import Native, FakeBrain


class ClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = ThreadStore(self.root / 'threads.db')
        self.native = Native(self.temp.name, FakeBrain())
        self.native.url = 'http://native.test'
        self.client = ThreadClient(self.native, self.store, public_url='https://web.test')
        self.client.runtime.brain = self.native.brain
        self.client.runtime.prompt_timeout = 1
        self.thread = await self.client.register(self.native.sessions['ses_old'], {'path': '/recon/PROGRESS.md'})

    async def asyncTearDown(self):
        await self.client.runtime.close()
        self.store.close()
        self.temp.cleanup()

    async def rotate(self):
        rotation = self.store.request_rotation(self.thread['id'])
        with patch('src.opencode.thread_runtime.asyncio.sleep', new=AsyncMock()):
            await self.client.runtime.step(self.thread['id'])
        self.assertIsNone(self.store.rotation(self.thread['id']))
        return rotation['new_sid']

    async def test_same_topic_after_two_rotations_and_restart(self):
        bridge = Store(self.root / 'bridge.db')
        self.addCleanup(bridge.close)
        bridge.bind(7, 80, 'ses_old', self.temp.name)
        bot = SimpleNamespace(create_forum_topic=AsyncMock(),
                              send_message=AsyncMock(return_value=SimpleNamespace(message_id=10)))
        sync = TopicSync(bot, self.client, bridge, 7)
        new = await self.rotate()
        await self.client.prompt('ses_old', 'first new message', 'msg_from_tg')
        await self.client.runtime.drain(self.store.by_id(self.thread['id']))
        await sync.sync_thread(self.store.by_id(self.thread['id']))
        self.assertEqual(self.native.user_prompts[-1][0], new)
        self.assertEqual(bot.send_message.await_args.kwargs['message_thread_id'], 80)
        self.assertNotIn('reply_markup', bot.send_message.await_args.kwargs)
        await self.rotate()
        await sync.sync_thread(self.store.by_id(self.thread['id']))
        await TopicSync(bot, self.client, bridge, 7).sync_thread(self.store.by_id(self.thread['id']))
        bot.create_forum_topic.assert_not_awaited()
        self.assertEqual(bot.send_message.await_count, 2)
        self.assertEqual(bridge.get(7, 80)['session_id'], 'ses_old')

    async def test_every_predecessor_points_to_newest_real_session(self):
        second = await self.rotate()
        newest = await self.rotate()
        for sid in ['ses_old', second]:
            self.assertIn(conversation_url('https://web.test', newest), self.native.entries[sid])
            self.assertEqual(self.native.sessions[sid]['permissions'][0]['effect'], 'deny')
            self.assertTrue(self.native.sessions[sid]['archived'])
        self.assertTrue(self.native.sessions[newest]['title'].endswith(' (live)'))

    async def test_queued_during_preparation_goes_to_verified_successor_once(self):
        original = self.client.runtime.brain.write

        async def write(*args):
            await self.client.prompt('ses_old', 'queued during handoff', 'msg_queued')
            await original(*args)

        self.client.runtime.brain.write = write
        new = await self.rotate()
        await self.client.runtime.drain(self.store.by_id(self.thread['id']))
        await self.client.prompt('ses_old', 'queued during handoff', 'msg_queued')
        await self.client.runtime.drain(self.store.by_id(self.thread['id']))
        self.assertEqual([p for p in self.native.user_prompts if p[1] == 'msg_queued'],
                         [(new, 'msg_queued', 'queued during handoff')])

    async def test_events_hide_old_session_and_keep_native_client_unmodified(self):
        newest = await self.rotate()
        events = [{'type': 'server.connected', 'data': {}},
                  {'type': 'session.text.delta', 'data': {'sessionID': 'ses_old', 'delta': 'archive'}},
                  {'type': 'session.text.delta', 'data': {'sessionID': newest, 'delta': 'live'}}]

        @asynccontextmanager
        async def stream():
            async def rows():
                for row in events:
                    yield copy.deepcopy(row)
            yield rows()

        self.native.events = stream
        async with self.client.events() as rows:
            routed = [row async for row in rows]
        self.assertEqual(len(routed), 2)
        self.assertEqual(routed[1]['data'], {'sessionID': 'ses_old', 'delta': 'live'})
        self.assertEqual((await self.native.session('ses_old'))['id'], 'ses_old')
        self.assertEqual((await self.native.session(newest))['id'], newest)

    async def test_single_project_skips_duplicate_root_discovery(self):
        self.client.single_project_thread = True
        directory = Path(self.thread["directory"]).resolve()
        self.client.roots = [directory.parent]
        self.native.request = AsyncMock(return_value={"data": [
            {"id": "ses_extra", "location": {"directory": str(directory)}}]})
        await self.client.discover()
        self.native.request.assert_awaited_once()
        self.assertEqual(len(self.store.all()), 1)

    async def test_retired_test_thread_cannot_create_another_topic(self):
        self.store.retire(self.thread['id'])
        self.assertEqual(self.store.all(), [])
        self.assertIsNotNone(self.store.resolve('ses_old'))
        self.assertEqual((await self.client.register(self.native.sessions['ses_old'],
                         {'path': '/recon/PROGRESS.md'}))['id'], self.thread['id'])
        self.assertEqual(self.store.all(), [])
