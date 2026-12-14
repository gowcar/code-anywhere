import json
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


if __name__ == "__main__":
    unittest.main()
