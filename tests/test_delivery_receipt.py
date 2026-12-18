"""Delivery status follows native user events and survives a bridge restart."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from src import api_server, bot, cli_delivery


class ReceiptTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.enterContext(patch.object(cli_delivery, 'DB', Path(self.temp.name) / 'delivery.sqlite3'))

    def reserve(self, message, text='同一个前缀但后半句不同', offsets=None):
        return cli_delivery.reserve(42, message, 7, '/w', '%9', 'codex', text, offsets or {'/old': 300})

    def signed(self, position, text='同一个前缀但后半句不同', path='/old'):
        return cli_delivery.accept(42, 7, '/w', 'codex', path, position, text)

    def test_old_history_and_common_prefix_do_not_sign_a_new_input(self):
        self.assertTrue(self.reserve(101))
        self.assertFalse(self.reserve(101))
        cli_delivery.advance(42, 101, 'sending')
        cli_delivery.advance(42, 101, 'submitted')
        self.assertIsNone(self.signed(299))
        self.assertIsNone(self.signed(300, text='同一个前缀但后半句不同再多一点'))
        self.assertEqual(cli_delivery.latest(42, 7)['state'], 'submitted')
        self.assertEqual(self.signed(300), 101)
        self.assertEqual(cli_delivery.latest(42, 7)['state'], 'accepted')

    def test_new_rollout_receives_first_input_and_cannot_sign_twice(self):
        for message in (101, 102):
            self.reserve(message)
            cli_delivery.advance(42, message, 'sending')
        self.assertEqual(self.signed(0, path='/new'), 101)
        self.assertEqual(self.signed(0, path='/new'), 101)
        self.assertEqual(cli_delivery.latest(42, 7, 102)['state'], 'sending')
        self.assertEqual(self.signed(42, path='/new'), 102)

    async def test_delivery_command_reports_original_receipt_without_touching_cli(self):
        self.reserve(101)
        cli_delivery.advance(42, 101, 'sending')
        self.signed(0, path='/new')
        self.reserve(102)
        message = SimpleNamespace(chat_id=42, message_thread_id=7,
                                  reply_to_message=SimpleNamespace(message_id=101), reply_text=AsyncMock())
        update = SimpleNamespace(message=message, effective_user=SimpleNamespace(id=1))
        with patch.object(bot, 'auth_check', return_value=True), \
             patch.object(bot.backends, 'command', AsyncMock()) as command:
            await bot.cmd_delivery(update, None)
        self.assertIn('已收到', message.reply_text.await_args.args[0])
        command.assert_not_awaited()

    async def test_sync_rebinds_when_claude_pane_tag_changes(self):
        sessions = {'old-sid': {'tmux_pane': '%24', 'backend': 'claude'}}
        tag = {'session_id': 'new-sid', 'transcript_path': '/p/new-sid.jsonl'}
        with patch.dict(api_server.terminal_sessions, sessions, clear=True), \
             patch.object(bot.backends, 'claude_session', AsyncMock(return_value=tag)), \
             patch.object(bot, '_rebind_claude', AsyncMock()) as rebind:
            await bot._sync_claude_session('%24', '/w')
        rebind.assert_awaited_once()

    async def test_paste_followed_by_modal_never_sends_enter(self):
        picker = 'Where should the new conversation run?\n› 1. Use current Git worktree'
        with patch.object(bot, '_capture_pane', AsyncMock(return_value=picker)), \
             patch.object(bot.backends, 'command', AsyncMock()) as command, \
             patch.object(bot.asyncio, 'sleep', AsyncMock()):
            with self.assertRaisesRegex(RuntimeError, 'menu before submission'):
                await bot._inject_tmux('%9', '测试投递', verify_codex=True)
        self.assertNotIn('Enter', [call.args[-1] for call in command.await_args_list])
