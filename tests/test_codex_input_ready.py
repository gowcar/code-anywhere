"""Native /new menus must never consume Telegram user text as a selection."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from src import agent_sessions, api_server, bot
from src.codex_ui import current_location_selected, new_location_prompt


# Captured from an isolated Codex 0.170.0 terminal in a temporary Git repository.
PICKER = """Where should the new conversation run?
› 1. Use current Git worktree  Keep using the current working directory
  2. Create new Git worktree   Create a separate checkout of this repository in
                               another directory
enter select · esc back"""
READY = "› Ask Codex to do anything\n  GPT-6.1-Sol high · /w"


class CodexInputReadyTests(unittest.IsolatedAsyncioTestCase):
    def test_current_and_legacy_picker_are_confirmations(self):
        for screen in (PICKER, "Where should the new conversation run?\n› 1. Current checkout\n  2. New worktree"):
            with self.subTest(screen=screen):
                self.assertTrue(new_location_prompt(screen))
                self.assertTrue(current_location_selected(screen))
                self.assertEqual(agent_sessions.screen_state(screen)[0], "waiting_confirmation")
        self.assertFalse(new_location_prompt(READY))

    async def test_pending_picker_is_completed_before_input_is_ready(self):
        with patch.object(bot, "_capture_pane", AsyncMock(side_effect=[PICKER, PICKER, READY, READY])), \
             patch.object(bot.backends, "command", AsyncMock()) as command, \
             patch.object(bot.asyncio, "sleep", AsyncMock()):
            self.assertTrue(await bot._codex_input_ready("%9"))
        command.assert_awaited_once_with("tmux", "send-keys", "-t", "%9", "Enter")

    async def test_new_worktree_is_never_accepted(self):
        moved = PICKER.replace("› 1.", "  1.").replace("  2.", "› 2.")
        self.assertFalse(current_location_selected(moved))
        with patch.object(bot, "_capture_pane", AsyncMock(side_effect=[moved, PICKER, READY])), \
             patch.object(bot.backends, "command", AsyncMock()) as command, \
             patch.object(bot.asyncio, "sleep", AsyncMock()):
            self.assertTrue(await bot._finish_codex_new("%9"))
        self.assertEqual([call.args[-1] for call in command.await_args_list], ["Up", "Enter"])

    async def test_unknown_screen_or_existing_draft_blocks_input(self):
        for screen in ("", "Agent command center\nenter open  n new", "› 未提交草稿", "Do you trust this folder?"):
            with self.subTest(screen=screen), patch.object(bot, "_capture_pane", AsyncMock(return_value=screen)):
                self.assertFalse(await bot._codex_input_ready("%9"))

    async def test_busy_terminal_with_empty_composer_accepts_steering(self):
        with patch.object(bot, "_capture_pane", AsyncMock(return_value="• Working (3s • esc to interrupt)\n" + READY)):
            self.assertTrue(await bot._codex_input_ready("%9"))

    async def test_picker_timeout_blocks_input_and_does_not_press_enter_again(self):
        now = [0.0]
        async def advance(seconds):
            now[0] += seconds
        with patch.object(bot, "_capture_pane", AsyncMock(return_value=PICKER)), \
             patch.object(bot.backends, "command", AsyncMock()) as command, \
             patch.object(bot.time, "time", side_effect=lambda: now[0]), \
             patch.object(bot.asyncio, "sleep", side_effect=advance):
            self.assertFalse(await bot._codex_input_ready("%9"))
        command.assert_awaited_once_with("tmux", "send-keys", "-t", "%9", "Enter")

    async def test_telegram_does_not_inject_or_mark_input_when_terminal_is_blocked(self):
        message = SimpleNamespace(
            message_thread_id=206, chat_id=34, chat=SimpleNamespace(type="supergroup"),
            text="不能被菜单吞掉", caption=None, photo=None, document=None, video=None,
            audio=None, voice=None, sticker=None, reply_to_message=None,
            message_id=100, reply_text=AsyncMock())
        update = SimpleNamespace(message=message, effective_user=SimpleNamespace(id=77))
        with patch.object(bot, "auth_check", return_value=True), \
             patch.object(bot.config, "CHAT_ID", 34), \
             patch.object(bot.projects, "get_path", return_value="/w"), \
             patch.object(bot, "_find_pane_for_project", AsyncMock(return_value="%9")), \
             patch.object(bot.backends, "get_backend", return_value="codex"), \
             patch.object(bot, "_capture_pane", AsyncMock(return_value="Agent command center")), \
             patch.object(bot, "_inject_tmux", AsyncMock()) as inject, \
             patch.object(bot, "start_typing") as typing, \
             patch.object(api_server, "mark_tg_input") as mark, \
             patch.object(api_server, "register_pane_watcher", AsyncMock()) as register:
            await bot._handle_message(update, SimpleNamespace(bot=object()))
        inject.assert_not_awaited()
        typing.assert_not_called()
        mark.assert_not_called()
        register.assert_not_awaited()
        self.assertIn("本条没有发出", message.reply_text.await_args.args[0])


if __name__ == "__main__":
    unittest.main()
