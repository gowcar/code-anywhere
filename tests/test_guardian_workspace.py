import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import backends, model_prefs, projects, state
from src.guardian import workspace as guardian


class GuardianWorkspaceTests(unittest.TestCase):
    def test_bootstrap_binds_context_and_sets_default_codex_model(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "guardian"
            with patch.object(projects, "BINDINGS_FILE", root / "bindings.json"), \
                 patch.object(projects, "_bindings", {}), \
                 patch.object(state, "STATE_FILE", root / "state.json"), \
                 patch.object(state, "topic_dirs", {}), \
                 patch.object(state, "last_dir", None), \
                 patch.object(state, "trusted_dirs", set()), \
                 patch.object(backends, "PREFERENCES_FILE", root / "backends.json"), \
                 patch.object(model_prefs, "PREFS_FILE", root / "models.json"), \
                 patch.object(model_prefs, "LEGACY_CLAUDE_PERMISSIONS", root / "legacy.json"):
                result = guardian.ensure_guardian_workspace(4708, workspace)
                self.assertEqual(result, workspace.resolve())
                self.assertEqual(projects.get_path(4708), str(workspace.resolve()))
                self.assertEqual(backends.get_backend(str(workspace)), "codex")
                self.assertEqual(
                    model_prefs.get(str(workspace), "codex")["model"],
                    "gpt-6-astra",
                )
                self.assertTrue((workspace / "recon" / "PROGRESS.md").exists())
                self.assertIn("break-glass", (workspace / "AGENTS.md").read_text())
                self.assertEqual(
                    json.loads((root / "state.json").read_text())["topic_dirs"]["4708"],
                    str(workspace.resolve()),
                )

    def test_existing_model_and_rules_are_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "guardian"
            workspace.mkdir()
            (workspace / "AGENTS.md").write_text("custom")
            model_file = root / "models.json"
            model_file.write_text(json.dumps({str(workspace.resolve()): {"codex": {"model": "custom-model"}}}))
            with patch.object(projects, "BINDINGS_FILE", root / "bindings.json"), \
                 patch.object(projects, "_bindings", {}), \
                 patch.object(state, "STATE_FILE", root / "state.json"), \
                 patch.object(state, "topic_dirs", {}), \
                 patch.object(state, "last_dir", None), \
                 patch.object(state, "trusted_dirs", set()), \
                 patch.object(backends, "PREFERENCES_FILE", root / "backends.json"), \
                 patch.object(model_prefs, "PREFS_FILE", model_file), \
                 patch.object(model_prefs, "LEGACY_CLAUDE_PERMISSIONS", root / "legacy.json"):
                guardian.ensure_guardian_workspace(4708, workspace)
                self.assertEqual((workspace / "AGENTS.md").read_text(), "custom")
                self.assertEqual(model_prefs.get(str(workspace), "codex")["model"], "custom-model")
                backends.set_backend(str(workspace), "claude")
                guardian.ensure_guardian_workspace(4708, workspace)
                self.assertEqual(backends.get_backend(str(workspace)), "claude")

    def test_guardian_process_uses_independent_state_and_hook_port(self):
        with tempfile.TemporaryDirectory() as directory:
            env = {
                **os.environ,
                "CODE_ANYWHERE_ROLE": "guardian",
                "CODE_ANYWHERE_NO_BOT_TOKEN": "1",
                "CODE_ANYWHERE_PROCESS_STATE_DIR": directory,
                "BOT_PORT": "15000",
                "GUARDIAN_PORT": "15001",
            }
            script = """
import json, os
from src import config, projects, backends, model_prefs, permissions, rotation, api_server, bot
paths = [config.STATE_FILE, projects.BINDINGS_FILE, backends.PREFERENCES_FILE,
         backends.SESSIONS_FILE, model_prefs.PREFS_FILE, permissions.PERMISSIONS_FILE,
         rotation.STATE_FILE, api_server.WATCH_OFFSETS_FILE, bot.KEYBOARD_FILE]
print(json.dumps({'paths': [str(p) for p in paths], 'port': config.BOT_PORT,
                  'token': config.BOT_TOKEN, 'env_token': os.getenv('BOT_TOKEN'),
                  'launch': backends.launch_env_args('claude')}))
"""
            result = subprocess.run([sys.executable, "-c", script], env=env,
                                    check=True, capture_output=True, text=True)
            data = json.loads(result.stdout)
            self.assertTrue(all(Path(p).parent == Path(directory) / "guardian" for p in data["paths"]))
            self.assertEqual(data["port"], 15001)
            self.assertIsNone(data["token"])
            self.assertIsNone(data["env_token"])
            self.assertIn("CA_BOT_PORT=15001", data["launch"])


if __name__ == "__main__":
    unittest.main()
