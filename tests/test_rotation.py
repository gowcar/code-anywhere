"""自动换新会话：压缩满 3 次 → 一轮结束时交接 → 交接完成后换新会话（事件驱动）。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from src import bot, rotation


class RotationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for p in (patch.object(rotation, "STATE_FILE", Path(self.tmp.name) / "state.json"),
                  patch.object(rotation, "ROTATE_AFTER", 3),
                  patch.object(rotation.asyncio, "sleep", AsyncMock())):
            p.start()
            self.addCleanup(p.stop)
        self.inject = AsyncMock()
        self.clear = AsyncMock(return_value=(True, "/clear"))
        for p in (patch.object(bot, "_inject_tmux", self.inject), patch.object(bot, "clear_session", self.clear),
                  patch.object(bot, "_capture_pane", AsyncMock(return_value="❯ ")),
                  patch.object(bot, "_find_pane_for_project", AsyncMock(return_value="%9"))):
            p.start()
            self.addCleanup(p.stop)

    def reply(self, text):
        return patch("src.agent_sessions.recent_messages", return_value={"last_assistant_message": {"text": text}})

    async def turn_end(self):
        await rotation.on_turn_end("sid", "/w", None, "%9", "/t.jsonl")

    def test_signals(self):
        self.assertTrue(rotation.is_compaction({"type": "compacted"}))
        self.assertTrue(rotation.is_compaction({"type": "system", "subtype": "compact_boundary"}))
        self.assertTrue(rotation.is_turn_end({"type": "system", "subtype": "turn_duration"}, "claude"))
        self.assertFalse(rotation.is_turn_end({"type": "system", "subtype": "turn_duration"}, "codex"))

    async def test_rotates_after_three_compactions_with_handoff(self):
        rotation.on_compaction("sid")
        rotation.on_compaction("sid")
        await self.turn_end()
        self.inject.assert_not_awaited()                          # 才 2 次，不动
        rotation.on_compaction("sid")
        await self.turn_end()
        self.assertIn(rotation.HANDOFF_MARK, self.inject.await_args.args[1])   # 第 3 次后的一轮结束：发交接
        with self.reply("已写进 PROGRESS。\n交接完成：继续"):
            await self.turn_end()
        self.clear.assert_awaited_once_with("/w")
        self.assertEqual(self.inject.await_args.args[1], rotation.CONTINUE_TEXT)   # 有待办：新会话接着做
        self.assertEqual(rotation._load(), {})

    async def test_no_pending_work_means_no_continue_message(self):
        for _ in range(3):
            rotation.on_compaction("sid")
        await self.turn_end()
        with self.reply("交接完成：无待办"):
            await self.turn_end()
        self.clear.assert_awaited_once()
        self.assertEqual(self.inject.await_count, 1)               # 只有交接那一条

    async def test_codex_rotation_registers_successor_without_waiting_for_user_input(self):
        from src import api_server
        for _ in range(3):
            rotation.on_compaction('sid')
        await self.turn_end()
        order = []
        offsets = {'/old-rollout': 123}
        def snapshot():
            order.append('snapshot')
            return offsets
        async def clear(cwd):
            order.append('clear')
            return True, '/new'
        async def inject(*args):
            order.append('continue')
        def expect(pane, cwd, anchor, input_text):
            order.append('persist')
            self.assertEqual(anchor, offsets)
            self.assertEqual(input_text, rotation.CONTINUE_TEXT)
        async def register(*args, **kwargs):
            order.append('watch')
            self.assertEqual(kwargs['start_offsets'], offsets)
            return True
        with self.reply('交接完成：继续'), \
             patch.object(bot.backends, 'get_backend', return_value='codex'), \
             patch.object(bot.backends, 'codex_transcript_offsets', side_effect=snapshot), \
             patch.object(bot, 'clear_session', side_effect=clear), \
             patch.object(bot, '_inject_tmux', side_effect=inject), \
             patch.object(api_server, 'expect_pane_watcher', side_effect=expect), \
             patch.object(api_server, 'register_pane_watcher', side_effect=register) as watch:
            await self.turn_end()
        self.assertEqual(order, ['snapshot', 'clear', 'persist', 'continue', 'watch'])
        watch.assert_awaited_once_with('%9', '/w', start_offsets=offsets)

    async def test_handoff_not_done_retries_once_then_waits_for_next_compaction(self):
        for _ in range(3):
            rotation.on_compaction("sid")
        await self.turn_end()
        with self.reply("我先看看这个 bug"):
            await self.turn_end()                                  # 跑题：退回待换
            await self.turn_end()                                  # 再发一次交接
            await self.turn_end()                                  # 还是没交接：放下
        self.clear.assert_not_awaited()
        self.assertEqual(self.inject.await_count, 2)
        self.assertEqual(rotation._load()["sid"]["phase"], "")
        rotation.on_compaction("sid")                              # 下一次压缩重新进入待换
        self.assertEqual(rotation._load()["sid"]["phase"], "pending")

    async def test_busy_or_queued_input_waits(self):
        for _ in range(3):
            rotation.on_compaction("sid")
        with patch.object(bot, "_capture_pane", AsyncMock(return_value="✶ Thinking… (3s)\nPress up to edit queued messages")):
            await self.turn_end()
        self.inject.assert_not_awaited()

class ClearSessionTests(unittest.IsolatedAsyncioTestCase):
    async def test_codex_new_accepts_current_checkout_picker(self):
        screens = AsyncMock(side_effect=[
            "› Ask Codex to do anything",       # initial idle check
            "› /new",                          # first Enter only accepts command completion
            "Where should the new conversation run?\n› 1. Current checkout\n  2. New worktree",
            "Where should the new conversation run?\n› 1. Current checkout\n  2. New worktree",
            "› Ask Codex to do anything",       # fresh thread ready
        ])
        command = AsyncMock()
        with patch.object(bot.backends, "get_backend", return_value="codex"), \
             patch.object(bot.backends, "codex_transcript", AsyncMock(return_value=None)), \
             patch.object(bot, "_find_pane_for_project", AsyncMock(return_value="%9")), \
             patch.object(bot, "_capture_pane", screens), \
             patch.object(bot.backends, "command", command), \
             patch.object(bot.projects, "get_topic", return_value=None), \
             patch.object(bot.asyncio, "sleep", AsyncMock()):
            ok, detail = await bot.clear_session("/w")
        self.assertTrue(ok)
        self.assertEqual(detail, "/new")
        enters = [call for call in command.await_args_list if call.args[-1] == "Enter"]
        self.assertEqual(len(enters), 3)  # completion, submit /new, accept Current checkout


if __name__ == "__main__":
    unittest.main()
