"""SeaTalk admin commands stay in the bound topic and page selected history."""

import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from src import seatalk_worker_admin as admin


def message(thread=4703, user=7, chat=42, chat_type="private"):
    msg = SimpleNamespace(chat_id=chat, message_thread_id=thread,
                          chat=SimpleNamespace(type=chat_type), reply_text=AsyncMock())
    return SimpleNamespace(effective_message=msg, effective_user=SimpleNamespace(id=user))


class SeatalkWorkerAdminTests(unittest.TestCase):
    def setUp(self):
        admin_id = patch.object(admin, "ADMIN_USER_ID", 7)
        admin_id.start()
        self.addCleanup(admin_id.stop)

    def test_api_does_not_follow_redirects_with_admin_key(self):
        with patch.dict(os.environ, {"SEATALK_WORKER_ADMIN_KEY": "a" * 64,
                                      "SEATALK_WORKER_ADMIN_URL": "https://st.example.test"}), \
             patch.object(admin.httpx, "get",
                          return_value=admin.httpx.Response(302, headers={"location": "https://other.test"})) as get:
            with self.assertRaises(RuntimeError):
                admin._api("/_internal/admin/workers")
            self.assertFalse(get.call_args.kwargs["follow_redirects"])
        with patch.dict(os.environ, {"SEATALK_WORKER_ADMIN_KEY": "invalid"}), \
             patch.object(admin.httpx, "get") as get:
            with self.assertRaises(RuntimeError):
                admin._api("/_internal/admin/workers")
            get.assert_not_called()

    def test_only_one_user_in_exact_bound_topic(self):
        with patch.object(admin.config, "CHAT_ID", 42), \
             patch.object(admin.config, "ALLOWED_USERS", {7}), \
             patch.object(admin.config, "ALLOW_ALL", False), \
             patch.object(admin.projects, "get_topic", return_value=4703):
            allowed = lambda **changes: admin.authorized(**{
                "chat_id": 42, "thread_id": 4703, "user_id": 7, "chat_type": "private", **changes})
            self.assertTrue(allowed())
            self.assertFalse(allowed(thread_id=4704))
            self.assertFalse(allowed(user_id=8))
            self.assertFalse(allowed(chat_id=43))
            self.assertFalse(allowed(thread_id=None))
            with patch.object(admin.config, "ALLOWED_USERS", {7, 8}):
                self.assertFalse(allowed())
            with patch.object(admin.config, "ALLOWED_USERS", {8}):
                self.assertFalse(allowed(user_id=8))

    def test_command_does_not_query_data_from_other_topic(self):
        upd = message(thread=4704)
        with patch.object(admin.config, "CHAT_ID", 42), \
             patch.object(admin.config, "ALLOWED_USERS", {7}), \
             patch.object(admin.config, "ALLOW_ALL", False), \
             patch.object(admin.projects, "get_topic", return_value=4703), \
             patch.object(admin, "_get", AsyncMock()) as get:
            asyncio.run(admin.cmd_workers(upd, None))
            get.assert_not_awaited()
            upd.effective_message.reply_text.assert_not_awaited()

    def test_callback_rechecks_user_and_topic(self):
        for user, thread in ((8, 4703), (7, 4704)):
            upd = message(thread=thread)
            query = SimpleNamespace(data="sw:valid", from_user=SimpleNamespace(id=user),
                                    message=upd.effective_message, answer=AsyncMock())
            with patch.object(admin.config, "CHAT_ID", 42), \
                 patch.object(admin.config, "ALLOWED_USERS", {7}), \
                 patch.object(admin.config, "ALLOW_ALL", False), \
                 patch.object(admin.projects, "get_topic", return_value=4703), \
                 patch.object(admin, "_render", AsyncMock()) as render:
                asyncio.run(admin.handle_callback(SimpleNamespace(callback_query=query)))
                render.assert_not_awaited()
                query.answer.assert_awaited_once()

    def test_remote_worker_connection_is_labeled_unverified(self):
        async def read(_path):
            return {"worker": {"id": "worker-remote", "accountId": "43", "phase": "current"},
                    "connection": {"state": "not-local", "phase": None},
                    "ads": {"state": "not-ready", "snapshot": {"conversations": 2},
                            "sync": {"updatedAt": 1700000000000}}}
        with patch.object(admin, "_get", read):
            text, _ = asyncio.run(admin._worker("worker-remote"))
        self.assertIn("其他实例持有，未直接核实", text)
        self.assertIn("ADS 切流门禁", text)

    def test_list_and_callback_show_metadata_only(self):
        worker = {"id": "worker-1", "phase": "current", "accountId": "123",
                  "accountEmail": "owner@example.test"}
        async def read(path):
            if path == "/_internal/admin/workers":
                return {"workers": [worker], "queriedAt": 1700000000000}
            if path.endswith("/conversations?page=0"):
                return {"worker": worker, "available": True, "total": 1, "phase": "reported-finished",
                        "observedAt": 1700000000000, "conversations": [{"type": "group", "id": "44",
                            "displayName": "Project Room", "latestAt": 1700000000000}]}
            raise AssertionError(path)
        with patch.object(admin.config, "CHAT_ID", 42), \
             patch.object(admin.config, "ALLOWED_USERS", {7}), \
             patch.object(admin.config, "ALLOW_ALL", False), \
             patch.object(admin.projects, "get_topic", return_value=4703), \
             patch.object(admin, "_get", read):
            upd = message()
            asyncio.run(admin.cmd_workers(upd, None))
            text = upd.effective_message.reply_text.await_args.args[0]
            self.assertIn("owner@example.test", text)
            self.assertIn("账号 ID 123", text)
            self.assertNotIn("worker-1", text)
            buttons = upd.effective_message.reply_text.await_args.kwargs["reply_markup"].inline_keyboard
            self.assertEqual(buttons[0][0].text, "owner@example.test")
            self.assertNotIn("PRIVATE MESSAGE BODY", text)
            details, markup = asyncio.run(admin._sessions("worker-1", 0))
            self.assertIn("owner@example.test", details)
            self.assertIn("Project Room · 群聊 ID 44", details)
            self.assertIn("Project Room", markup.inline_keyboard[0][0].text)
            query = SimpleNamespace(data="sw:missing", from_user=SimpleNamespace(id=7),
                                    message=upd.effective_message, answer=AsyncMock())
            asyncio.run(admin.handle_callback(SimpleNamespace(callback_query=query)))
            query.answer.assert_awaited_once()

    def test_conversation_name_in_detail_and_safe_fallback(self):
        worker = {"id": "worker-1", "accountId": "123", "accountEmail": "owner@example.test"}
        async def read(path):
            if path.endswith("/messages"):
                return {"messages": [], "hasMore": False}
            return {"worker": worker, "type": "group", "id": "44", "displayName": "Project Room",
                    "messages": 0, "inSnapshot": False}
        with patch.object(admin, "_get", read):
            details, _ = asyncio.run(admin._conversation("worker-1", "group", "44", 0))
        self.assertIn("ADS 会话 Project Room · 群聊 ID 44", details)
        self.assertEqual(admin._conversation_label({"type": "group", "id": "44", "displayName": "44"}),
                         "未命名群聊 · 群聊 ID 44")
        self.assertEqual(admin._conversation_label({"type": "group", "id": "44", "displayName": "bad\nname"}),
                         "未命名群聊 · 群聊 ID 44")
        button = admin._conversation_button({"type": "group", "id": "44", "displayName": "Long name " * 15})
        self.assertLessEqual(len(button), 60)
        self.assertTrue(button.endswith("群聊 ID 44"))

    def test_conversation_history_pages_and_summary_are_explicit(self):
        worker = {"id": "worker-1", "accountId": "123", "accountEmail": "owner@example.test"}
        paths = []
        async def read(path):
            paths.append(path)
            if path.endswith("/messages"):
                return {"type": "group", "id": "44", "displayName": "Project Room", "hasMore": True,
                        "nextBefore": "1000.0000000000000001", "messages": [{"sentAt": 1000,
                        "sender": "person@example.test", "text": "first page", "summarizable": True}]}
            if "?before=" in path:
                return {"messages": [{"sentAt": 900, "sender": "person@example.test",
                                      "text": "older page"}], "hasMore": False}
            if path.endswith("/messages?limit=30"):
                return {"type": "group", "id": "44", "displayName": "Project Room",
                        "messages": [{"sentAt": 1000, "sender": "person@example.test",
                                      "text": "first page", "summarizable": True}],
                        "historyComplete": False}
            return {"worker": worker, "type": "group", "id": "44", "displayName": "Project Room",
                    "messages": 2, "history": {"complete": False}}
        with patch.object(admin, "_get", read):
            details, buttons = asyncio.run(admin._conversation("worker-1", "group", "44", 0))
            self.assertIn("first page", details)
            self.assertIn("历史覆盖未证实完整", details)
            actions = [admin._actions[button.callback_data[3:]][1]
                       for row in buttons.inline_keyboard for button in row]
            earlier = next(action for action in actions if action[0] == "history")
            older, older_buttons = asyncio.run(admin._render(earlier))
            self.assertIn("older page", older)
            older_actions = [admin._actions[button.callback_data[3:]][1]
                             for row in older_buttons.inline_keyboard for button in row]
            summarize = next(action for action in older_actions if action[0] == "summary")
            with patch("src.seatalk_conversation_summary.summarize", return_value="讨论了计划，尚待确认。") as model:
                summary, summary_buttons = asyncio.run(admin._render(summarize))
            model.assert_called_once()
            self.assertIn("讨论了计划，尚待确认。", summary)
            self.assertIn("最近 1 条", summary)
            self.assertIn("历史覆盖未证实完整", summary)
            back = admin._actions[summary_buttons.inline_keyboard[0][0].callback_data[3:]][1]
            self.assertEqual(back, earlier)
        self.assertTrue(any("?before=1000.0000000000000001" in path for path in paths))
        self.assertTrue(any("/messages?limit=30" in path for path in paths))


if __name__ == "__main__":
    unittest.main()
