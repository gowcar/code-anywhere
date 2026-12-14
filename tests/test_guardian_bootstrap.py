import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from src import backends, config, model_prefs, projects, state
from src.guardian.bootstrap import bootstrap_guardian


class GuardianBootstrapTests(unittest.IsolatedAsyncioTestCase):
    async def test_creates_thread_binds_workspace_and_persists_id(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bot = SimpleNamespace(
                create_forum_topic=AsyncMock(return_value=SimpleNamespace(message_thread_id=4708)),
                send_message=AsyncMock(),
            )
            with patch.object(config, "CHAT_ID", 42), \
                 patch.object(config, "GUARDIAN_THREAD_ID", None), \
                 patch.object(config, "GUARDIAN_WORKSPACE", root / "guardian"), \
                 patch.object(config, "CONFIG_FILE", root / "config.env"), \
                 patch.object(projects, "BINDINGS_FILE", root / "bindings.json"), \
                 patch.object(projects, "_bindings", {}), \
                 patch.object(state, "STATE_FILE", root / "state.json"), \
                 patch.object(state, "topic_dirs", {}), \
                 patch.object(state, "last_dir", None), \
                 patch.object(state, "trusted_dirs", set()), \
                 patch.object(backends, "PREFERENCES_FILE", root / "backends.json"), \
                 patch.object(model_prefs, "PREFS_FILE", root / "models.json"), \
                 patch.object(model_prefs, "LEGACY_CLAUDE_PERMISSIONS", root / "legacy.json"), \
                 patch("src.guardian.bootstrap.ensure_quick_keyboard", AsyncMock()) as keyboard:
                topic_id = await bootstrap_guardian(bot)
            self.assertEqual(topic_id, 4708)
            bot.create_forum_topic.assert_awaited_once_with(chat_id=42, name="Guardian")
            bot.send_message.assert_awaited_once()
            keyboard.assert_awaited_once_with(bot, 42, 4708)
            self.assertIn("GUARDIAN_THREAD_ID=4708", (root / "config.env").read_text())
            self.assertEqual((root / "config.env").stat().st_mode & 0o777, 0o600)

    async def test_existing_binding_is_reused_without_duplicate_thread(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = (root / "guardian").resolve()
            bot = SimpleNamespace(create_forum_topic=AsyncMock(), send_message=AsyncMock())
            with patch.object(config, "CHAT_ID", -100), \
                 patch.object(config, "GUARDIAN_THREAD_ID", None), \
                 patch.object(config, "GUARDIAN_WORKSPACE", workspace), \
                 patch.object(config, "CONFIG_FILE", root / "config.env"), \
                 patch.object(projects, "BINDINGS_FILE", root / "bindings.json"), \
                 patch.object(projects, "_bindings", {4708: str(workspace)}), \
                 patch.object(state, "STATE_FILE", root / "state.json"), \
                 patch.object(state, "topic_dirs", {}), \
                 patch.object(state, "last_dir", None), \
                 patch.object(state, "trusted_dirs", set()), \
                 patch.object(backends, "PREFERENCES_FILE", root / "backends.json"), \
                 patch.object(model_prefs, "PREFS_FILE", root / "models.json"), \
                 patch.object(model_prefs, "LEGACY_CLAUDE_PERMISSIONS", root / "legacy.json"):
                topic_id = await bootstrap_guardian(bot)
            self.assertEqual(topic_id, 4708)
            bot.create_forum_topic.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
