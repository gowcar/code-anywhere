import asyncio
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from telegram import Update
from telegram.error import BadRequest, TimedOut
from telegram.ext import ApplicationHandlerStop

from src.opencode.bridge import Bridge
from src.opencode.store import Store
from src.opencode.topic_sync import TopicSync


class Client:
    def __init__(self):
        self.metadata = {}
        self.title = None
        self.history = [
            {'id': 'msg_olduser', 'type': 'user', 'text': 'prior question'},
            {'id': 'msg_oldanswer', 'type': 'assistant', 'time': {'completed': 1},
             'content': [{'type': 'text', 'text': 'old reply\n' * 1500}]},
        ]

    async def session(self, sid):
        return {'id': sid, 'title': self.title, 'time': {}, 'metadata': self.metadata}

    async def messages(self, sid):
        for message in self.history:
            yield message

    async def request(self, method, path, **kwargs):
        return {'data': []}


class TopicSyncTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / 'bridge.db')
        self.client = Client()
        self.bot = SimpleNamespace(create_forum_topic=AsyncMock(return_value=SimpleNamespace(message_thread_id=60)),
                                   edit_forum_topic=AsyncMock(),
                                   send_message=AsyncMock(return_value=SimpleNamespace(message_id=1)))
        self.sync = TopicSync(self.bot, self.client, self.store, 7, public_url='https://example.test')
        self.thread = {'id': 'thr_project', 'canonical_sid': 'ses_project', 'title': 'project', 'directory': self.temp.name}

    async def asyncTearDown(self):
        self.store.close()
        self.temp.cleanup()

    async def test_binding_and_history_receipts_survive_restart_without_replay(self):
        await self.sync.sync_thread(self.thread)
        await TopicSync(self.bot, self.client, self.store, 7).sync_thread(self.thread)
        self.bot.create_forum_topic.assert_awaited_once()
        self.bot.send_message.assert_awaited_once()
        self.assertEqual(self.store.threads()[0]['session_id'], 'ses_project')
        self.assertTrue(self.store.sent('ses_project:msg_oldanswer:text:0:1'))
        bridge = Bridge(self.bot, self.client, self.store, {7})
        await bridge.reconcile(self.store.threads()[0])
        self.bot.send_message.assert_awaited_once()
        await bridge.drafts.close()

    async def test_wizard_owned_session_does_not_race_topic_creation(self):
        self.client.metadata = {'code_anywhere_project_wizard': 'job'}
        await self.sync.sync_thread(self.thread)
        self.bot.create_forum_topic.assert_not_awaited()
        self.assertEqual(self.store.threads(), [])

    async def test_native_title_leads_topic_instead_of_saved_placeholder(self):
        self.thread['title'] = 'New session'
        self.client.title = '排查消息通知'
        await self.sync.sync_thread(self.thread)
        self.bot.create_forum_topic.assert_awaited_once_with(chat_id=7,
            name=f'排查消息通知 · {Path(self.temp.name).name}')
        self.assertFalse(self.store.topic_job(self.thread['id'])['title_pending'])

    async def test_placeholder_is_replaced_once_without_recreating_topic(self):
        self.thread['title'] = 'New session'
        await self.sync.sync_thread(self.thread)
        self.assertTrue(self.store.topic_job(self.thread['id'])['title_pending'])
        self.client.title = '排查消息通知'
        restarted = TopicSync(self.bot, self.client, self.store, 7)
        await restarted.sync_thread(self.thread)
        self.client.title = '第二个标题'
        await restarted.sync_thread(self.thread)
        self.bot.edit_forum_topic.assert_awaited_once_with(chat_id=7, message_thread_id=60,
            name=f'排查消息通知 · {Path(self.temp.name).name}')
        self.bot.create_forum_topic.assert_awaited_once()
        self.bot.send_message.assert_awaited_once()

    async def test_telegram_rename_cancels_pending_auto_title(self):
        self.thread['title'] = 'New session'
        await self.sync.sync_thread(self.thread)
        update = Update.de_json({'update_id': 1, 'message': {
            'message_id': 61, 'date': 0, 'chat': {'id': 7, 'type': 'private'},
            'message_thread_id': 60, 'from': {'id': 7, 'first_name': 'User', 'is_bot': False},
            'forum_topic_edited': {'name': '人工命名'},
        }}, None)
        bridge = Bridge(self.bot, self.client, self.store, {7})
        with self.assertRaises(ApplicationHandlerStop):
            await bridge.handle_update(update, None)
        self.client.title = '原生标题'
        await self.sync.sync_thread(self.thread)
        self.bot.edit_forum_topic.assert_not_awaited()

    async def test_unknown_create_result_stays_blocked_across_restart(self):
        self.bot.create_forum_topic.side_effect = TimedOut()
        with self.assertRaises(TimedOut):
            await self.sync.sync_thread(self.thread)
        await TopicSync(self.bot, self.client, self.store, 7).sync_thread(self.thread)
        self.bot.create_forum_topic.assert_awaited_once()
        self.assertEqual(self.store.threads(), [])

    async def test_definite_rejection_can_retry(self):
        self.bot.create_forum_topic.side_effect = BadRequest('not allowed')
        with self.assertRaises(BadRequest):
            await self.sync.sync_thread(self.thread)
        self.bot.create_forum_topic.side_effect = None
        await self.sync.sync_thread(self.thread)
        self.assertEqual(len(self.store.threads()), 1)

    async def test_crash_after_topic_creation_recovers_without_duplicate_topic(self):
        self.store.topic_phase('thr_project', 'topic', 60)
        await self.sync.sync_thread(self.thread)
        self.bot.create_forum_topic.assert_not_awaited()
        self.assertEqual(self.store.threads()[0]['topic_id'], 60)
