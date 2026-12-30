"""Telegram outbox survives restarts and recognizes only native user receipts."""
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from src import bot, tg_delivery


class DurableDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        p = patch.object(tg_delivery, "DB_PATH", self.root / "delivery.sqlite3")
        p.start()
        self.addCleanup(p.stop)

    def test_idempotent_outbox_and_receipt(self):
        first = tg_delivery.remember(34, 56, 78, "/project", "do this")
        second = tg_delivery.remember(34, 57, 78, "/project", "then this")
        self.assertTrue(tg_delivery.has_prior_pending(34, 78, second["id"], second["created"]))
        self.assertEqual(first["status"], "pending")
        self.assertEqual(tg_delivery.attempted(first["id"], pause=0), 1)
        self.assertEqual([row["id"] for row in tg_delivery.due()], [first["id"], second["id"]])
        self.assertEqual(tg_delivery.remember(34, 56, 78, "/project", "do this")["attempts"], 1)
        with self.assertRaises(ValueError):
            tg_delivery.remember(34, 56, 78, "/project", "different")
        self.assertTrue(tg_delivery.notified(first["id"]))
        self.assertFalse(tg_delivery.notified(first["id"]))
        tg_delivery.received(first["id"])
        self.assertFalse(tg_delivery.has_prior_pending(34, 78, second["id"], second["created"]))
        self.assertEqual([row["id"] for row in tg_delivery.due()], [second["id"]])
        self.assertIsNone(tg_delivery.get(first["id"])["text"])

    def test_new_codex_rollout_receipt_after_old_binding(self):
        home = self.root / "codex"
        day = time.localtime()
        folder = home / "sessions" / f"{day.tm_year}" / f"{day.tm_mon:02}" / f"{day.tm_mday:02}"
        folder.mkdir(parents=True)
        old = folder / "rollout-old.jsonl"
        new = folder / "rollout-new.jsonl"
        cwd = str(self.root / "project")
        Path(cwd).mkdir()
        key = "tg:34:56"
        meta = lambda sid: json.dumps({"type": "session_meta", "payload": {"id": sid, "cwd": cwd}}) + "\n"
        item = lambda role: json.dumps({"type": "response_item", "payload": {"type": "message", "role": role,
                                         "content": [{"type": "input_text", "text": tg_delivery.payload("do this", key)}]}}) + "\n"
        old.write_text(meta("old") + item("assistant"))
        new.write_text(meta("new") + item("user"))
        db = sqlite3.connect(home / "state_5.sqlite")
        db.execute("CREATE TABLE threads (cwd TEXT, rollout_path TEXT)")
        db.execute("INSERT INTO threads VALUES (?,?)", (cwd, str(old)))
        db.execute("INSERT INTO threads VALUES (?,?)", (cwd, str(new)))
        db.commit(); db.close()
        with patch.dict("os.environ", {"CODEX_HOME": str(home)}):
            self.assertEqual(tg_delivery.native_receipt(cwd, "codex", key, time.time() - 10), str(new))
            new.write_text(meta("new") + item("assistant"))
            self.assertIsNone(tg_delivery.native_receipt(cwd, "codex", key, time.time() - 10))


class RetryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        patcher = patch.object(tg_delivery, "DB_PATH", Path(self.temp.name) / "delivery.sqlite3")
        patcher.start(); self.addCleanup(patcher.stop)
        self.row = tg_delivery.remember(34, 56, 78, self.temp.name, "原消息")
        self.fake_bot = SimpleNamespace(send_message=AsyncMock())

    async def test_restart_finds_receipt_before_replaying(self):
        with patch.object(bot.backends, "get_backend", return_value="codex"), \
             patch.object(tg_delivery, "native_receipt", return_value="/new-rollout"), \
             patch.object(bot, "_find_pane_for_project", AsyncMock(return_value="%177")), \
             patch("src.api_server.register_pane_watcher", AsyncMock(return_value=True)) as bind, \
             patch.object(bot, "_inject_tmux", AsyncMock()) as inject:
            await bot._retry_tg_delivery(self.fake_bot, self.row)
        self.assertEqual(tg_delivery.get(self.row["id"])["status"], "received")
        bind.assert_awaited_once_with("%177", self.temp.name, transcript_path="/new-rollout")
        inject.assert_not_awaited()

    async def test_restart_replays_same_marker_on_empty_input(self):
        with patch.object(bot.backends, "get_backend", return_value="codex"), \
             patch.object(tg_delivery, "native_receipt", return_value=None), \
             patch.object(bot, "_find_pane_for_project", AsyncMock(return_value="%177")), \
             patch.object(bot, "_capture_pane", AsyncMock(return_value="› Ask Codex to do anything")), \
             patch.object(bot, "_transcript_position", AsyncMock(return_value=None)), \
             patch.object(bot.backends, "codex_transcript_offsets", return_value={}), \
             patch.object(bot, "_inject_tmux", AsyncMock()) as inject, \
             patch.object(bot, "_confirm_delivery", AsyncMock()), \
             patch("src.api_server.mark_tg_input"), \
             patch("src.api_server.mark_tg_reply_target"), \
             patch("src.api_server.register_pane_watcher", AsyncMock(return_value=True)):
            await bot._retry_tg_delivery(self.fake_bot, self.row)
        inject.assert_awaited_once_with("%177", tg_delivery.payload("原消息", self.row["id"]))
        self.assertEqual(tg_delivery.get(self.row["id"])["attempts"], 1)


if __name__ == "__main__":
    unittest.main()
