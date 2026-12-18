import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from src import api_server, backends, bot, cli_delivery, rotation, telegram_ui, turn_status, watcher_recovery as recovery


def event(kind, text, uid):
    return json.dumps({'type': 'event_msg', 'payload': {'type': 'item_completed',
        'item': {'type': kind, 'id': uid, 'content': [{'type': 'Text', 'text': text}]}}}) + '\n'


class RecoveryStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.enterContext(patch.object(recovery, 'FILE', Path(self.temp.name) / 'pending.json'))

    def test_earliest_snapshot_survives_later_inputs_and_reload(self):
        first = recovery.expect('/w', 'codex', '%1', 7, {'/old': 42}, recovery.input_hash('first input'))
        second = recovery.expect('/w', 'codex', '%1', 7, {'/old': 90, '/new': 500}, recovery.input_hash('second input'))
        self.assertEqual(second['id'], first['id'])
        self.assertEqual(recovery.get('/w', 'codex', 7)['offsets'], {'/old': 42})
        self.assertNotIn('first input', recovery.FILE.read_text())
        self.assertEqual(len(second['input_hashes']), 2)
        self.assertEqual(recovery.FILE.stat().st_mode & 0o777, 0o600)

    def test_reassigned_backend_gets_new_intent_and_stale_completion_cannot_clear_it(self):
        first = recovery.expect('/w', 'codex', '%1', 7, {})
        new = recovery.expect('/w', 'claude', '%2', 7, {'/new': 10})
        recovery.complete('/w', first['id'])
        self.assertEqual(recovery.get('/w', 'claude', 7)['id'], new['id'])
        self.assertIsNone(recovery.get('/w', 'claude', 8))
        recovery.complete('/w', new['id'])
        self.assertEqual(recovery.pending(), {})

    def test_failed_cleanup_retains_request_for_retry(self):
        first = recovery.expect('/w', 'codex', '%1', 7, {})
        with patch.object(recovery, '_save', side_effect=OSError('disk unavailable')):
            recovery.complete('/w', first['id'])
        self.assertEqual(recovery.get('/w', 'codex', 7)['id'], first['id'])


class DelayedBindingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cwd = str(self.root / 'project')
        Path(self.cwd).mkdir()
        self.fake_bot = SimpleNamespace(send_message=AsyncMock(), send_message_draft=AsyncMock())
        for context in (
            patch.object(recovery, 'FILE', self.root / 'pending.json'),
            patch.object(cli_delivery, 'DB', self.root / 'delivery.sqlite'),
            patch.object(api_server, 'WATCH_OFFSETS_FILE', self.root / 'offsets.json'),
            patch.object(api_server, '_watch_offsets', None),
            patch.object(api_server, '_bot', self.fake_bot),
            patch.object(telegram_ui, 'drafts', telegram_ui.PrivateDrafts()),
            patch.object(api_server, '_binding_recovery_task', None),
            patch.object(api_server.config, 'CHAT_ID', 42),
            patch.object(api_server.projects, 'get_topic', return_value=7),
            patch.dict(api_server.terminal_sessions, {}, clear=True),
            patch.dict(api_server._watchers, {}, clear=True),
            patch.dict(api_server._pending_tg_inputs, {}, clear=True),
            patch.object(backends, 'get_backend', return_value='codex'),
            patch.object(backends, 'pane_processes', AsyncMock(return_value=['123'])),
            patch.object(backends, 'command', AsyncMock(return_value='full')),
            patch.object(backends, 'remember_codex'),
            patch.object(bot, '_find_pane_for_project', AsyncMock(return_value='%7')),
            patch.dict(bot._project_locks, {}, clear=True),
            patch.object(turn_status, 'STATE_DB', self.root / 'turn.sqlite3'),
            patch.object(rotation, 'STATE_FILE', self.root / 'rotation.json'),
        ):
            self.enterContext(context)

    async def asyncTearDown(self):
        await api_server.stop_watchers()

    async def wait_for_reply(self):
        for _ in range(60):
            if self.fake_bot.send_message.await_count:
                return
            await asyncio.sleep(.05)
        self.fail('recovered reply not forwarded')

    async def test_late_transcript_recovers_first_reply_without_reinjecting_input(self):
        old = self.root / 'rollout-old.jsonl'
        old.write_text(event('AgentMessage', 'old history must not replay', 'old'))
        offsets = {str(old): old.stat().st_size}
        cli_delivery.reserve(42, 101, 7, self.cwd, '%7', 'codex', 'new request', offsets)
        cli_delivery.advance(42, 101, 'sending')
        cli_delivery.advance(42, 101, 'submitted')
        api_server.expect_pane_watcher('%7', self.cwd, offsets)
        with patch.object(backends, 'codex_transcript', AsyncMock(return_value=None)):
            self.assertFalse(await api_server.register_pane_watcher('%7', self.cwd, _attempts=1))
        self.assertTrue(recovery.pending())
        new = self.root / 'rollout-new.jsonl'
        new.write_text(event('UserMessage', 'new request', 'user') + event('AgentMessage', 'recovered first reply', 'reply'))
        # A later input's snapshot must not replace the earlier missing-file=0 anchor.
        api_server.expect_pane_watcher('%7', self.cwd, {str(new): new.stat().st_size})
        with patch.object(backends, 'codex_transcript', AsyncMock(return_value=('new', str(new)))), \
             patch.object(bot, '_inject_tmux', AsyncMock()) as inject:
            await api_server.retry_watcher_bindings_once()
            await self.wait_for_reply()
            inject.assert_not_awaited()
            self.fake_bot.send_message.assert_awaited_once()
            self.assertIn('recovered first reply', self.fake_bot.send_message.await_args.kwargs['text'])
            self.assertEqual(cli_delivery.latest(42, 7, 101)['state'], 'accepted')
            await api_server.retry_watcher_bindings_once()
            self.assertEqual(recovery.pending(), {})
            await asyncio.sleep(.6)  # commit the processed byte cursor
            await api_server.stop_watchers()
            api_server._watchers.clear()
            api_server._watch_offsets = None  # restore solely from disk
            await api_server.register_pane_watcher('%7', self.cwd, resume_saved=True)
            await asyncio.sleep(.6)
            self.fake_bot.send_message.assert_awaited_once()

    async def test_existing_log_starts_after_snapshot_not_old_history(self):
        log = self.root / 'rollout.jsonl'
        log.write_text(event('AgentMessage', 'old history', 'old'))
        api_server.expect_pane_watcher('%7', self.cwd, {str(log): log.stat().st_size})
        with log.open('a') as stream:
            stream.write(event('AgentMessage', 'new reply only', 'new'))
        with patch.object(backends, 'codex_transcript', AsyncMock(return_value=('sid', str(log)))):
            await api_server.retry_watcher_bindings_once()
            await self.wait_for_reply()
        self.fake_bot.send_message.assert_awaited_once()
        self.assertIn('new reply only', self.fake_bot.send_message.await_args.kwargs['text'])

    async def test_restart_before_log_exists_keeps_pending_anchor(self):
        recovery.expect(self.cwd, 'codex', '%old', 7, {'/old': 17})
        restored = json.loads(recovery.FILE.read_text())
        self.assertEqual(restored[self.cwd]['offsets'], {'/old': 17})
        log = self.root / 'rollout-new.jsonl'
        log.write_text(event('AgentMessage', 'reply completed while bridge was down', 'reply'))
        with patch.object(backends, 'codex_transcript', AsyncMock(return_value=('sid', str(log)))):
            # retry helper operates on the file, with no original coroutine or offsets argument
            await api_server.retry_watcher_bindings_once()
            await self.wait_for_reply()
        self.fake_bot.send_message.assert_awaited_once()

    async def test_reassigned_topic_does_not_bind_or_send_into_wrong_chat(self):
        recovery.expect(self.cwd, 'codex', '%7', 7, {})
        with patch.object(api_server.projects, 'get_topic', return_value=8), \
             patch.object(backends, 'codex_transcript', AsyncMock()) as identify:
            await api_server.retry_watcher_bindings_once()
        identify.assert_not_awaited()
        self.assertTrue(recovery.pending())

    async def test_cursor_is_persisted_before_watcher_can_start(self):
        log = self.root / 'rollout-new.jsonl'
        log.write_text(event('AgentMessage', 'reply', 'reply'))
        api_server.expect_pane_watcher('%7', self.cwd, {})
        real_create = asyncio.create_task
        seen = []
        def create(coroutine, **kwargs):
            saved = json.loads(api_server.WATCH_OFFSETS_FILE.read_text())
            seen.append(saved[str(log)][0])
            return real_create(coroutine, **kwargs)
        with patch.object(backends, 'codex_transcript', AsyncMock(return_value=('sid', str(log)))), \
             patch.object(api_server.asyncio, 'create_task', side_effect=create):
            self.assertTrue(await api_server.register_pane_watcher('%7', self.cwd))
        self.assertEqual(seen, [0])

    async def test_failed_cursor_write_retains_intent_without_starting_watcher(self):
        log = self.root / 'rollout-new.jsonl'
        log.write_text(event('AgentMessage', 'reply', 'reply'))
        api_server.expect_pane_watcher('%7', self.cwd, {})
        with patch.object(backends, 'codex_transcript', AsyncMock(return_value=('sid', str(log)))), \
             patch.object(api_server.os, 'open', side_effect=OSError('disk unavailable')):
            with self.assertRaises(OSError):
                await api_server.register_pane_watcher('%7', self.cwd)
        self.assertTrue(recovery.pending())
        self.assertFalse(api_server._watchers)
        self.assertIsNone(api_server.saved_watch_offset(str(log), log.stat().st_size))

    async def test_claude_hook_preserves_pending_anchor(self):
        log = self.root / 'claude.jsonl'
        log.write_text(json.dumps({'type': 'assistant', 'message': {'content': [
            {'type': 'text', 'text': 'reply before delayed hook'}]}}) + '\n')
        recovery.expect(self.cwd, 'claude', '%7', 7, {})
        request = SimpleNamespace(json=AsyncMock(return_value={
            'cwd': self.cwd, 'session_id': 'claude', 'tmux_pane': '%7', 'transcript_path': str(log)}))
        with patch.object(backends, 'get_backend', return_value='claude'), \
             patch.object(backends, 'claude_runtime_mode', AsyncMock(return_value='full')), \
             patch.object(backends, 'remember_claude', AsyncMock()):
            await api_server.handle_session_start(request)
            await self.wait_for_reply()
        self.assertIn('reply before delayed hook', self.fake_bot.send_message.await_args.kwargs['text'])
        self.assertEqual(recovery.pending(), {})

    def test_recovered_user_echo_suppression_is_scoped_to_its_byte_position(self):
        log = str(self.root / 'rollout.jsonl')
        metadata = {'input_receipts': [{'hash': recovery.input_hash('same input'), 'end': None}]}
        api_server.save_watch_offset(log, 0, metadata=metadata)
        self.assertTrue(api_server._consume_recovered_input(log, 'same input', 120))
        api_server._watch_offsets = None
        self.assertTrue(api_server._consume_recovered_input(log, 'same input', 120))
        self.assertFalse(api_server._consume_recovered_input(log, 'same input', 240))
