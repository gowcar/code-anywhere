import asyncio
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
import aiohttp
from unittest.mock import AsyncMock, patch

from telegram.ext import ApplicationHandlerStop
from telegram.error import BadRequest

from src.opencode.bridge import Bridge
from src.opencode.store import Store, input_id


class BridgeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / "control.sqlite3")
        self.store.bind(42, 7, "ses_test", self.temp.name)
        self.thread = self.store.get(42, 7)
        self.bot = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=9)),
                                   send_message_draft=AsyncMock())
        self.client = SimpleNamespace(request=AsyncMock(return_value={"data": []}),
                                      prompt=AsyncMock(), interrupt=AsyncMock(),
                                      session=AsyncMock(return_value={"time": {}, "model": {"id": "gpt", "providerID": "yard"}}))
        self.bridge = Bridge(self.bot, self.client, self.store, {100})
        self.files = patch("src.opencode.bridge.send_linked_attachments", new=AsyncMock())
        self.files.start()

    async def asyncTearDown(self):
        await self.bridge.drafts.close()
        self.store.close()
        self.temp.cleanup()
        self.files.stop()

    async def event(self, kind, **data):
        await self.bridge.event({"id": "evt_" + kind, "type": kind, "data": {"sessionID": "ses_test", **data}})
        await asyncio.sleep(0)

    async def test_only_public_text_streams_and_final_persists_once(self):
        await self.event("session.execution.started")
        await self.event("session.reasoning.delta", delta="private reasoning")
        await self.event("session.text.delta", assistantMessageID="msg_answer", ordinal=0, delta="你好")
        self.assertEqual(self.bridge.drafts.turns[7].text, "你好")
        await self.event("session.text.ended", assistantMessageID="msg_answer", ordinal=0, text="你好世界")
        await self.event("session.text.ended", assistantMessageID="msg_answer", ordinal=0, text="你好世界")
        await self.event("session.execution.succeeded")
        self.assertEqual(self.bot.send_message.await_count, 1)
        self.assertEqual(self.bot.send_message.call_args.kwargs["text"], "你好世界")
        self.assertNotIn(7, self.bridge.drafts.turns)
        self.assertEqual(self.bridge.buffers, {})

    async def test_private_tool_progress_reuses_draft_without_creating_messages(self):
        await self.event('session.execution.started')
        draft = self.bridge.drafts.turns[7]
        for _ in range(12):
            await self.event('session.tool.called')
        self.bot.send_message.assert_not_awaited()
        self.assertIs(self.bridge.drafts.turns[7], draft)
        self.assertEqual(draft.pending_text, '⚙️ OpenCode 正在调用工具')
        self.assertEqual(draft.text, '')

        await self.event('session.step.started')
        self.assertEqual(draft.pending_text, '⏳ 正在处理…')
        await self.event('session.text.delta', assistantMessageID='msg_tool_reply', ordinal=0, delta='公开正文')
        await self.event('session.tool.called')
        self.assertEqual(draft.text, '公开正文')
        self.bot.send_message.assert_not_awaited()
        await self.event('session.execution.succeeded')
        self.assertNotIn(7, self.bridge.drafts.turns)
        await self.event('session.tool.called')
        self.assertNotIn(7, self.bridge.drafts.turns)

    async def test_archived_topic_points_to_owner_without_forwarding(self):
        self.store.db.execute("insert into archived_topics values(42,8,'Guardian')")
        update = SimpleNamespace(api_kwargs={}, callback_query=None, effective_chat=SimpleNamespace(id=42),
            effective_user=SimpleNamespace(id=100), effective_message=SimpleNamespace(message_thread_id=8, text="hi"))
        with self.assertRaises(ApplicationHandlerStop):
            await self.bridge.handle_update(update, None)
        self.assertIn("Guardian", self.bot.send_message.await_args.kwargs["text"])
        self.client.prompt.assert_not_awaited()

    async def test_foreign_session_cannot_reach_bound_topic(self):
        await self.bridge.event({"type": "session.text.delta", "data": {"sessionID": "ses_other", "delta": "secret"}})
        self.bot.send_message.assert_not_awaited()
        self.assertEqual(self.bridge.drafts.turns, {})

    async def test_compaction_delivery_and_empty_user_records_do_not_send_avatar_only_messages(self):
        records = [
            {'id': 'msg_compact', 'type': 'compaction', 'status': 'completed'},
            {'id': 'msg_empty', 'type': 'user', 'text': ' \n'},
            {'id': 'msg_internal', 'type': 'user', 'text': 'private handoff',
             'metadata': {'code_anywhere_internal': True}},
            {'id': 'msg_web', 'type': 'user', 'text': 'Actual WebUI question'},
        ]
        for record in records:
            self.client.request.return_value = {'data': record}
            await self.event('session.inbox.delivered', inboxID=record['id'])
        self.bot.send_message.assert_awaited_once()
        self.assertEqual(self.bot.send_message.await_args.kwargs['text'], '👤 Actual WebUI question')

        async def history(sid):
            for record in records:
                yield record

        self.client.messages = history
        self.client.request.return_value = {'data': []}
        await self.bridge.reconcile(self.thread)
        self.bot.send_message.assert_awaited_once()

    async def test_reconnect_reconciles_offline_reply_without_duplicate(self):
        async def history(sid):
            yield {"id": "msg_answer", "type": "assistant", "time": {"completed": 1},
                   "content": [{"type": "reasoning", "text": "secret"}, {"type": "text", "text": "completed offline"}]}
        self.client.messages = history
        await self.bridge.reconcile(self.thread)
        await self.bridge.reconcile(self.thread)
        await self.event("session.text.ended", assistantMessageID="msg_answer", ordinal=0, text="completed offline")
        self.assertEqual(self.bot.send_message.await_count, 1)
        self.assertEqual(self.bot.send_message.call_args.kwargs["text"], "completed offline")

    async def test_offline_failure_is_recovered_and_live_overlap_is_deduplicated(self):
        async def history(sid):
            yield {"id": "msg_failure", "type": "idle", "outcome": "failed"}
        self.client.messages = history
        await self.bridge.reconcile(self.thread)
        await self.bridge.event({"id": "evt_failure", "type": "session.execution.failed", "data": {"sessionID": "ses_test"}})
        self.assertEqual(self.bot.send_message.await_count, 1)

    async def test_stop_cancels_pending_and_queued_inputs_without_resuming(self):
        self.store.enqueue("msg_local", "ses_test", {"text": "do work"})
        self.client.request.return_value = {"data": [{"type": "user", "id": "msg_queued"}]}
        await self.bridge.stop(self.thread)
        self.assertEqual(self.store.pending(), [])
        self.client.request.assert_any_await("DELETE", "/api/session/ses_test/inbox/msg_queued")
        self.client.interrupt.assert_awaited_once_with("ses_test")

    def stop_update(self, text=None, callback=None, user=100):
        message = SimpleNamespace(message_thread_id=7, text=text, caption=None, effective_attachment=None)
        return SimpleNamespace(effective_message=message, effective_chat=SimpleNamespace(id=42),
            effective_user=SimpleNamespace(id=user), api_kwargs={},
            callback_query=SimpleNamespace(data=callback, answer=AsyncMock()) if callback else None)

    async def test_all_visible_stop_controls_interrupt_without_prompting_the_model(self):
        for update in (self.stop_update(text='⏹ 中断'), self.stop_update(text='/stop'),
                       self.stop_update(text='/abort'), self.stop_update(callback='oc:stop:now'),
                       self.stop_update(callback='lv:abort:7')):
            with self.subTest(update=update):
                self.client.interrupt.reset_mock()
                with self.assertRaises(ApplicationHandlerStop):
                    await self.bridge.handle_update(update, None)
                self.client.interrupt.assert_awaited_once_with('ses_test')
                self.client.prompt.assert_not_awaited()
                self.assertEqual(self.store.pending(), [])
                call = self.bot.send_message.await_args
                self.assertEqual(call.kwargs['message_thread_id'], 7)
                self.assertIn('中断请求已提交', call.kwargs['text'])

    async def test_stop_button_rejects_unauthorized_user(self):
        with self.assertRaises(ApplicationHandlerStop):
            await self.bridge.handle_update(self.stop_update(callback='oc:stop:now', user=999), None)
        self.client.interrupt.assert_not_awaited()

    async def test_stop_discards_only_target_topics_debounced_albums(self):
        self.store.add_album_message('42:7:album', {'message_id': 1})
        self.store.add_album_message('42:8:album', {'message_id': 2})
        task = asyncio.create_task(asyncio.sleep(60))
        self.bridge.albums['42:7:album'] = task
        await self.bridge.stop(self.thread)
        self.assertTrue(task.cancelled())
        self.assertEqual(set(self.store.albums()), {'42:8:album'})

    async def test_screen_and_status_use_the_persistent_keyboard(self):
        self.bridge.ready.set()
        self.client.session.return_value['id'] = 'ses_test'
        self.client.session.return_value['title'] = '排查消息通知'
        self.client.session.return_value['time'] = {'busy': 20, 'idle': 10}
        for text in ('/status', '/screen', '📸 看终端'):
            with self.assertRaises(ApplicationHandlerStop):
                await self.bridge.handle_update(self.stop_update(text=text), None)
            kwargs = self.bot.send_message.await_args.kwargs
            self.assertTrue(kwargs['text'].startswith('排查消息通知'))
            self.assertIn('正在处理', kwargs['text'])
            self.assertTrue(kwargs['reply_markup'].is_persistent)
            self.assertEqual([b.text for b in kwargs['reply_markup'].keyboard[0][1:]], ['📸 看终端', '⏹ 中断'])
        self.client.prompt.assert_not_awaited()
        self.client.interrupt.assert_not_awaited()

    async def test_permission_buttons_reply_with_v2_decision(self):
        await self.event("permission.asked", id="per_test", action="shell", resources=["pwd"])
        data = self.bot.send_message.call_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
        query = SimpleNamespace(data=data, answer=AsyncMock(), edit_message_text=AsyncMock())
        await self.bridge.callback(self.thread, query)
        self.client.request.assert_awaited_with("POST", "/api/session/ses_test/permission/per_test/reply", body={"decision": "once"})

    async def test_unauthorized_user_cannot_submit_input(self):
        update = SimpleNamespace(effective_message=SimpleNamespace(message_thread_id=7),
                                 effective_chat=SimpleNamespace(id=42), effective_user=SimpleNamespace(id=999),
                                 api_kwargs={})
        with self.assertRaises(ApplicationHandlerStop):
            await self.bridge.handle_update(update, None)
        self.client.prompt.assert_not_awaited()

    async def test_model_variant_is_persisted_on_the_same_session(self):
        query = SimpleNamespace(data="oc:effort:high", answer=AsyncMock(), edit_message_text=AsyncMock())
        await self.bridge.callback(self.thread, query)
        self.client.request.assert_awaited_with("POST", "/api/session/ses_test/model",
                                              body={"model": {"id": "gpt", "providerID": "yard", "variant": "high"}})

    async def test_reply_keyboard_shows_current_model_and_routes_to_same_model_menu(self):
        model = {"id": "gpt", "providerID": "yard", "variant": "high"}
        self.client.session.return_value["model"] = model
        self.client.request.return_value = {"data": {"window": {"model": model, "measured": 660, "limit": 1000}}}
        await self.event("session.text.ended", assistantMessageID="msg_answer", ordinal=0, text="Answer")
        keyboard = self.bot.send_message.await_args.kwargs['reply_markup']
        self.assertEqual(len(keyboard.keyboard), 1)
        label, screen, stop = [button.text for button in keyboard.keyboard[0]]
        self.assertEqual((label, screen, stop), ('⚙️ gpt·high·66%', '📸 看终端', '⏹ 中断'))

        self.client.request.return_value = {"data": [{**model, "name": "GPT"}]}
        menus = []
        for text in (label, '⚙️ gpt · high · context(66%)', 'gpt,high,context(66%)', '/model'):
            with self.assertRaises(ApplicationHandlerStop):
                await self.bridge.handle_update(self.stop_update(text=text), None)
            menus.append(self.bot.send_message.await_args.kwargs['reply_markup'])
        self.assertTrue(all(menu == menus[0] for menu in menus))
        self.client.prompt.assert_not_awaited()
        self.client.interrupt.assert_not_awaited()

    async def test_expired_callback_answer_does_not_drop_authenticated_selection(self):
        query = SimpleNamespace(data="oc:effort:high", answer=AsyncMock(side_effect=BadRequest("Query is too old")),
                                edit_message_text=AsyncMock())
        await self.bridge.callback(self.thread, query)
        self.client.request.assert_awaited_once()

    async def test_recovered_accepted_album_does_not_leave_a_thinking_draft(self):
        key = input_id(42, 7, 100)
        self.store.enqueue(key, "ses_test", {"text": "photo"})
        self.store.accept(key)
        self.assertTrue(await self.bridge.input(self.thread, [SimpleNamespace(message_id=100)], None))
        self.assertEqual(self.bridge.drafts.turns, {})
        self.client.prompt.assert_not_awaited()

    async def test_prompt_response_loss_keeps_the_same_durable_input_for_retry(self):
        self.store.enqueue("msg_pending", "ses_test", {"text": "hello"})
        self.client.prompt.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            await self.bridge.drain_inputs()
        self.assertEqual(len(self.store.pending()), 1)
        self.client.prompt.side_effect = None
        await self.bridge.drain_inputs()
        self.assertEqual(self.store.pending(), [])
        self.assertEqual(self.client.prompt.call_args_list[0], self.client.prompt.call_args_list[1])

    async def test_offline_input_is_saved_and_confirmed_without_a_stuck_draft(self):
        message = SimpleNamespace(message_id=101, text="hello", caption=None,
                                  reply_to_message=None, effective_attachment=None)
        self.assertTrue(await self.bridge.input(self.thread, [message], None))
        self.assertEqual(len(self.store.pending()), 1)
        self.client.prompt.assert_not_awaited()
        self.assertEqual(self.bridge.drafts.turns, {})
        self.assertIn("消息已保存", self.bot.send_message.call_args.kwargs["text"])

    async def test_stop_during_outage_reports_unconfirmed_remote_cancellation(self):
        self.store.enqueue("msg_pending", "ses_test", {"text": "hello"})
        self.client.request.side_effect = aiohttp.ClientConnectionError()
        await self.bridge.stop(self.thread)
        self.assertEqual(self.store.pending(), [])
        self.assertIn("远端停止尚未确认", self.bot.send_message.call_args.kwargs["text"])
