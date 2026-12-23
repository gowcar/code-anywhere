"""SeaTalk admin commands stay in the bound topic and never expose message bodies."""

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
        async def read(_path):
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


if __name__ == "__main__":
    unittest.main()
