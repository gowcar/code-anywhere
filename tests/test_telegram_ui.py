import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from src import telegram_ui
from src.telegram_gateway.routing import GatewayRouter
from src.ipc import WorkerTarget


class PrivateDraftTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.presenter = telegram_ui.PrivateDrafts()
        self.bot = SimpleNamespace(send_message_draft=AsyncMock())
        self.gap = patch.object(telegram_ui, "UPDATE_GAP", 0)
        self.gap.start()

    async def asyncTearDown(self):
        await self.presenter.close()
        self.gap.stop()

    async def until_calls(self, count):
        for _ in range(100):
            if self.bot.send_message_draft.await_count >= count:
                return
            await asyncio.sleep(0)
        self.fail(f"Expected {count} draft updates")

    async def test_native_thinking_then_real_public_deltas_use_same_draft(self):
        self.presenter.begin(self.bot, 42, 7)
        await self.until_calls(1)
        first = self.bot.send_message_draft.call_args.kwargs
        self.assertEqual(first["text"], telegram_ui.PENDING_TEXT)
        self.assertEqual(self.presenter.turns[7].text, "")
        self.assertTrue(first["api_kwargs"]["can_stop"])
        self.presenter.append(7, "你好")
        await self.until_calls(2)
        second = self.bot.send_message_draft.call_args.kwargs
        self.presenter.append(7, "，世界")
        await self.until_calls(3)
        third = self.bot.send_message_draft.call_args.kwargs
        self.assertEqual((second["text"], third["text"]), ("你好", "你好，世界"))
        self.assertEqual(first["draft_id"], third["draft_id"])
        route = GatewayRouter(7).route({
            "update_id": 1, "stopped_message_generation": {
                "chat": {"id": 42}, "draft_id": first["draft_id"],
            },
        })
        self.assertEqual((route.target, route.thread_id), (WorkerTarget.GUARDIAN, 7))

    async def test_finished_turn_cannot_send_late_draft_and_new_turn_is_empty(self):
        self.presenter.begin(self.bot, 42, 7)
        await self.until_calls(1)
        self.presenter.append(7, "partial")
        await self.until_calls(2)
        await self.presenter.pause(7)
        count = self.bot.send_message_draft.await_count
        self.presenter.append(7, "must not leak")
        await asyncio.sleep(0)
        self.assertEqual(self.bot.send_message_draft.await_count, count)
        self.presenter.begin(self.bot, 42, 7)
        await self.until_calls(count + 1)
        self.assertEqual(self.bot.send_message_draft.call_args.kwargs["text"], telegram_ui.PENDING_TEXT)

    async def test_whitespace_snapshot_uses_pending_label_without_polluting_deltas(self):
        self.presenter.begin(self.bot, 42, 7)
        await self.until_calls(1)
        self.presenter.replace(7, " \n\t")
        await self.until_calls(2)
        self.assertEqual(self.bot.send_message_draft.call_args.kwargs["text"], telegram_ui.PENDING_TEXT)
        self.presenter.replace(7, "实际回复")
        await self.until_calls(3)
        self.assertEqual(self.bot.send_message_draft.call_args.kwargs["text"], "实际回复")

    async def test_pending_activity_uses_same_draft_and_yields_to_reply_text(self):
        self.presenter.begin(self.bot, 42, 7)
        await self.until_calls(1)
        draft_id = self.bot.send_message_draft.await_args.kwargs['draft_id']
        self.presenter.set_pending_text(7, '工具运行中')
        await self.until_calls(2)
        self.assertEqual(self.bot.send_message_draft.await_args.kwargs['text'], '工具运行中')
        self.presenter.append(7, '公开正文')
        self.presenter.set_pending_text(7, '另一个工具运行中')
        await self.until_calls(3)
        final = self.bot.send_message_draft.await_args.kwargs
        self.assertEqual((final['draft_id'], final['text']), (draft_id, '公开正文'))

    async def test_group_chats_keep_existing_card_fallback(self):
        self.assertFalse(self.presenter.begin(self.bot, -100, 7))
        self.bot.send_message_draft.assert_not_awaited()

    async def test_status_card_stops_placeholder_and_prevents_its_return(self):
        from src import bot, liveness
        self.addCleanup(setattr, liveness, '_monitor', liveness._monitor)
        self.presenter.begin(self.bot, 42, 7)
        await self.until_calls(1)
        topic = liveness.Topic(7, state='running', turn_started=1, card_id=55)
        monitor = liveness.Monitor(SimpleNamespace(edit_message_text=AsyncMock()), 42)
        with patch.dict(liveness._topics, {7: topic}, clear=True), \
                patch.object(telegram_ui, 'drafts', self.presenter), \
                patch.object(bot, '_private_thread_mode', return_value=True):
            await monitor.update_card(topic, 20, force=True)
            self.assertNotIn(7, self.presenter.turns)
            count = self.bot.send_message_draft.await_count
            bot.start_typing(self.bot, 42, 7)
            await asyncio.sleep(0)
            self.assertNotIn(7, self.presenter.turns)
            self.assertEqual(self.bot.send_message_draft.await_count, count)

    async def test_status_card_does_not_stop_real_public_text_preview(self):
        self.presenter.begin(self.bot, 42, 7)
        self.presenter.append(7, '真实回复正文')
        await self.until_calls(1)
        await self.presenter.pause_placeholder(7)
        self.assertIn(7, self.presenter.turns)
        self.assertEqual(self.bot.send_message_draft.await_args.kwargs['text'], '真实回复正文')

    async def test_first_card_has_ownership_during_network_wait(self):
        from src import bot, liveness
        entered, release = asyncio.Event(), asyncio.Event()

        async def send_card(**kwargs):
            entered.set()
            await release.wait()
            return SimpleNamespace(message_id=99)

        card_bot = SimpleNamespace(send_message=send_card, delete_message=AsyncMock())
        self.addCleanup(setattr, liveness, '_monitor', liveness._monitor)
        monitor = liveness.Monitor(card_bot, 42)
        topic = liveness.Topic(7, state='running', turn_started=1)
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(liveness, 'CARDS_FILE', Path(directory) / 'cards.json'), \
             patch.dict(liveness._topics, {7: topic}, clear=True), \
             patch.object(telegram_ui, 'drafts', self.presenter), \
             patch.object(bot, '_private_thread_mode', return_value=True):
            sending = asyncio.create_task(monitor.update_card(topic, 20, force=True))
            try:
                await asyncio.wait_for(entered.wait(), timeout=2)
                self.assertIsNone(topic.card_id)  # The first message ID has not returned yet.
                self.assertTrue(liveness.has_status_card(7))
                bot.start_typing(self.bot, 42, 7)  # commentary arrives in this gap
                await asyncio.sleep(0)
                self.bot.send_message_draft.assert_not_awaited()
            finally:
                release.set()
                await sending
            self.assertEqual(topic.card_id, 99)
            self.assertFalse(topic.card_updating)

    async def test_shared_worker_starts_liveness_after_terminal_recovery(self):
        from src import api_server, config, liveness
        monitor = SimpleNamespace(run=AsyncMock())
        bot = object()

        async def recover():
            ctor.assert_called_once_with(bot, 42)
            monitor.run.assert_not_awaited()

        with patch.object(config, "CHAT_ID", 42), \
             patch.object(api_server, "_bot", bot), \
             patch.object(api_server.web, "AppRunner", return_value=SimpleNamespace(setup=AsyncMock())), \
             patch.object(api_server.web, "TCPSite", return_value=SimpleNamespace(start=AsyncMock())), \
             patch.object(api_server, "_recover_active_sessions", side_effect=recover) as recovery, \
             patch.object(api_server, "_retry_watcher_bindings", AsyncMock()), \
             patch.object(api_server, "_binding_recovery_task", None), \
             patch.object(api_server, "_liveness_task", None), \
             patch.object(liveness, "Monitor", return_value=monitor) as ctor:
            await api_server.start_api_server()
            await asyncio.sleep(0)
        recovery.assert_awaited_once()
        monitor.run.assert_awaited_once()

    def test_preview_limit_counts_emoji_without_splitting_surrogates(self):
        preview = telegram_ui.preview_tail("abc" + "😀" * 3000)
        self.assertLessEqual(len(preview.encode("utf-16-le")), 8000)
        self.assertNotIn("�", preview)
