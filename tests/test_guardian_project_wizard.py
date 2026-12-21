import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from telegram.error import BadRequest, TimedOut
from telegram.ext import ApplicationHandlerStop

from src.guardian.project_wizard import ProjectWizard, valid_name
from src.opencode.store import Store
from src.opencode.thread_store import conversation_url


class Client:
    def __init__(self):
        self.sessions = {}
        self.calls = []
        self.probe_fails = False
        self.created_titles = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def create_session(self, sid, directory, title=None, **kwargs):
        self.created_titles.append(title)
        self.sessions.setdefault(sid, {'id': sid, 'location': {'directory': directory}})

    async def session(self, sid):
        return self.sessions[sid]

    async def request(self, method, path, *, body=None, params=None, timeout=None):
        if path.endswith('/context/usage'):
            return {'data': {'window': {}}}
        self.calls.append((method, path, body))
        if path.endswith('/generate'):
            if self.probe_fails:
                raise ConnectionError('model unavailable')
            return {'data': {'text': body['prompt'].split('Reply exactly ')[1]}}
        if path == '/ca/threads':
            return {'data': {'id': 'thr_project'}}
        raise AssertionError(path)


class WizardTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.password = self.root / 'password'
        self.password.write_text('test')
        self.config = self.root / 'projects.json'
        self.config.write_text(json.dumps({'workspace_root': str(self.root / 'workspace'),
            'url': 'http://localhost:19457', 'password_file': str(self.password),
            'bridge_state': str(self.root / 'bridge.sqlite3'), 'public_url': 'https://example.test'}))
        self.config.chmod(0o600)
        self.client = Client()
        self.wizard = ProjectWizard(self.config, self.root / 'wizard.db', allowed_users={7},
                                   guardian_topic=80, client_factory=lambda *args: self.client)
        self.job = self.wizard.state.create(7, 80, 7)
        self.job = self.wizard.state.save(self.job, 'confirm', name='测试 project')
        self.bot = SimpleNamespace(create_forum_topic=AsyncMock(return_value=SimpleNamespace(message_thread_id=90)),
                                   send_message=AsyncMock(return_value=SimpleNamespace(message_id=1)))

    async def asyncTearDown(self):
        for task in self.wizard.tasks.values():
            task.cancel()
        await asyncio.gather(*self.wizard.tasks.values(), return_exceptions=True)
        self.temp.cleanup()

    def bindings(self):
        bridge = Store(self.root / 'bridge.sqlite3')
        try:
            return bridge.threads()
        finally:
            bridge.close()

    async def test_complete_project_is_one_restart_safe_operation(self):
        job = await self.wizard.create(self.bot, self.job)
        await self.wizard.create(self.bot, self.wizard.state.get(job['id']))
        project = self.root / 'workspace' / self.job['data']['name']
        self.assertTrue((project / 'AGENTS.md').exists())
        self.assertIn('当前位置', (project / 'recon/PROGRESS.md').read_text())
        self.assertEqual(job['state'], 'done')
        self.bot.create_forum_topic.assert_awaited_once()
        self.bot.send_message.assert_awaited_once()
        self.assertEqual(len(self.client.sessions), 1)
        self.assertTrue(all(t is None for t in self.client.created_titles))
        self.assertEqual(self.bindings()[0]['topic_id'], 90)
        self.assertEqual(job['data']['web_url'], conversation_url('https://example.test', job['data']['session_id']))

    async def test_name_form_leaves_quick_stop_to_the_runtime_handler(self):
        job = self.wizard.state.save(self.job, 'name')
        message = SimpleNamespace(chat_id=7,message_thread_id=80,reply_text=AsyncMock())
        update = SimpleNamespace(effective_message=message,effective_user=SimpleNamespace(id=7))
        for value in ['⏹ 中断','📸 看终端']:
            message.text = value
            await self.wizard.name(update,SimpleNamespace())
        self.assertEqual(self.wizard.state.get(job['id'])['state'],'name')
        message.reply_text.assert_not_awaited()

    async def test_existing_directory_is_never_adopted_or_overwritten(self):
        project = self.root / 'workspace' / self.job['data']['name']
        project.mkdir(parents=True)
        (project / 'keep.txt').write_text('user data')
        with self.assertRaises(FileExistsError):
            await self.wizard.create(self.bot, self.job)
        self.assertEqual((project / 'keep.txt').read_text(), 'user data')
        self.assertFalse((project / 'AGENTS.md').exists())
        self.assertFalse(self.client.sessions)
        self.bot.create_forum_topic.assert_not_awaited()

    async def test_model_failure_reuses_session_and_preserves_checkpoint_on_retry(self):
        self.client.probe_fails = True
        with self.assertRaises(ConnectionError):
            await self.wizard.create(self.bot, self.job)
        job = self.wizard.state.get(self.job['id'])
        self.assertEqual(job['state'], 'folder')
        self.bot.create_forum_topic.assert_not_awaited()
        checkpoint = Path(job['data']['directory']) / 'recon/PROGRESS.md'
        checkpoint.write_text('keep changes after first failure')
        self.client.probe_fails = False
        await self.wizard.create(self.bot, job)
        self.assertEqual(checkpoint.read_text(), 'keep changes after first failure')
        self.assertEqual(len(self.client.sessions), 1)
        self.assertEqual(len(self.bindings()), 1)

    async def test_uncertain_topic_outcome_never_creates_a_duplicate(self):
        self.bot.create_forum_topic.side_effect = TimedOut()
        with self.assertRaises(TimedOut):
            await self.wizard.create(self.bot, self.job)
        job = self.wizard.state.get(self.job['id'])
        self.assertEqual(job['state'], 'topic_unknown')
        with self.assertRaises(RuntimeError):
            await self.wizard.create(self.bot, job)
        self.bot.create_forum_topic.assert_awaited_once()
        self.assertEqual(self.bindings(), [])

    async def test_definite_topic_rejection_can_retry_without_recreating_session(self):
        self.bot.create_forum_topic.side_effect = BadRequest('missing permission')
        with self.assertRaises(BadRequest):
            await self.wizard.create(self.bot, self.job)
        job = self.wizard.state.get(self.job['id'])
        self.assertEqual(job['state'], 'thread')
        self.bot.create_forum_topic.side_effect = None
        job = await self.wizard.create(self.bot, job)
        self.assertEqual(job['state'], 'done')
        self.assertEqual(len(self.client.sessions), 1)

    async def test_welcome_failure_recovers_existing_binding(self):
        self.bot.send_message.side_effect = TimedOut()
        with self.assertRaises(TimedOut):
            await self.wizard.create(self.bot, self.job)
        job = self.wizard.state.get(self.job['id'])
        self.assertEqual(job['state'], 'topic')
        self.bot.send_message.side_effect = None
        job = await self.wizard.create(self.bot, job)
        self.assertEqual(job['state'], 'done')
        self.bot.create_forum_topic.assert_awaited_once()
        self.assertEqual(len(self.bindings()), 1)

    async def test_confirm_callback_does_not_wait_for_model_or_block_guardian(self):
        entered, release = asyncio.Event(), asyncio.Event()
        original = self.wizard.create
        async def delayed(*args):
            entered.set()
            await release.wait()
            return await original(*args)
        self.wizard.create = delayed
        message = SimpleNamespace(chat_id=7, message_thread_id=80, reply_text=AsyncMock())
        query = SimpleNamespace(data=f"newp:{self.job['id']}:create", message=message,
                                answer=AsyncMock(), edit_message_text=AsyncMock())
        update = SimpleNamespace(effective_message=message, effective_user=SimpleNamespace(id=7), callback_query=query)
        with self.assertRaises(ApplicationHandlerStop):
            await asyncio.wait_for(self.wizard.callback(update, SimpleNamespace(bot=self.bot)), 1)
        await asyncio.wait_for(entered.wait(), 1)
        self.assertEqual(self.wizard.state.get(self.job['id'])['state'], 'creating')
        self.assertEqual(len(self.wizard.state.resumable()), 1)
        release.set()
        await self.wizard.tasks[self.job['id']]
        self.assertEqual(self.wizard.state.get(self.job['id'])['state'], 'done')

    async def test_unsafe_names_and_wrong_user_cannot_create_projects(self):
        for name in ('../escape', '/tmp/escape', '.', '..', '', 'a/b', 'a\\b', ' hi', 'a\nline'):
            self.assertFalse(valid_name(name), name)
        message = SimpleNamespace(chat_id=7, message_thread_id=80)
        self.assertFalse(self.wizard.permitted(SimpleNamespace(effective_message=message,
                                                             effective_user=SimpleNamespace(id=8))))

    async def test_insecure_config_fails_before_filesystem_changes(self):
        self.config.chmod(0o644)
        with self.assertRaises(PermissionError):
            await self.wizard.create(self.bot, self.job)
        self.assertFalse((self.root / 'workspace').exists())
