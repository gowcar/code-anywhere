"""A refreshed catalog exposes only newly verified models and preserves local entries."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from provision import codex_freshness as freshness


class CatalogTests(unittest.TestCase):
    def test_new_models_skip_old_versions_and_hidden_models(self):
        existing = [{"slug": "gpt-6.1-sol", "visibility": "list"}]
        bundled = [{"slug": "gpt-6.3-astra", "visibility": "list"},
                   {"slug": "gpt-6.2-sol", "visibility": "list"},
                   {"slug": "gpt-5.5", "visibility": "list"},
                   {"slug": "gpt-6.4-secret", "visibility": "hide"}]
        self.assertEqual([m["slug"] for m in freshness.new_models(bundled, existing)],
                         ["gpt-6.3-astra", "gpt-6.2-sol"])

    def test_refresh_probes_and_keeps_custom_catalog(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            catalog = root / "models.json"
            old = {"models": [{"slug": "gpt-6.1-sol", "visibility": "list", "local": True}]}
            catalog.write_text(json.dumps(old))
            (root / "config.toml").write_text(f'model_catalog_json = "{catalog}"\n')
            bundled = {"models": [{"slug": "gpt-6.3-astra", "visibility": "list"},
                                  {"slug": "gpt-6.2-sol", "visibility": "list"}]}
            result = subprocess.CompletedProcess([], 0, stdout=json.dumps(bundled))
            with patch.object(freshness, "STATE_DIR", root), \
                 patch.object(freshness, "probe_model", side_effect=[True, False]) as probe, \
                 patch.object(freshness.subprocess, "run", return_value=result):
                report = freshness.refresh_catalog("codex", {"CODEX_HOME": directory})
                self.assertEqual(report["updated"], [])
                revised = {"models": [{"slug": "gpt-6.3-astra", "visibility": "list", "new": True},
                                      {"slug": "gpt-6.2-sol", "visibility": "list"}]}
                with patch.object(freshness.subprocess, "run",
                                  return_value=subprocess.CompletedProcess([], 0, stdout=json.dumps(revised))), \
                     patch.object(freshness, "probe_model", return_value=False):
                    again = freshness.refresh_catalog("codex", {"CODEX_HOME": directory})
                self.assertEqual(again["updated"], ["gpt-6.3-astra"])
                self.assertEqual(again["unavailable"], ["gpt-6.2-sol"])
                edited = json.loads(catalog.read_text())
                edited["models"][0]["local"] = "keep"
                catalog.write_text(json.dumps(edited))
                with patch.object(freshness.subprocess, "run",
                                  return_value=subprocess.CompletedProcess([], 0, stdout=json.dumps(revised))), \
                     patch.object(freshness, "probe_model", return_value=False):
                    freshness.refresh_catalog("codex", {"CODEX_HOME": directory})
                self.assertEqual(json.loads(catalog.read_text())["models"][0]["local"], "keep")
            self.assertEqual(report["added"], ["gpt-6.3-astra"])
            self.assertEqual(report["unavailable"], ["gpt-6.2-sol"])
            self.assertEqual([m["slug"] for m in json.loads(catalog.read_text())["models"]],
                             ["gpt-6.3-astra", "gpt-6.1-sol"])
            self.assertTrue(json.loads(catalog.read_text())["models"][0]["new"])
            self.assertEqual(json.loads((root / "models.json.before-code-anywhere").read_text()), old)
            self.assertEqual(probe.call_count, 2)


if __name__ == "__main__":
    unittest.main()
