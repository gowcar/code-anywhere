import importlib.util
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("opencode_setup", Path(__file__).parents[1] / "scripts/setup-opencode.py")
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)
check_spec = importlib.util.spec_from_file_location("opencode_check", Path(__file__).parents[1] / "scripts/opencode-check-internal.py")
checker = importlib.util.module_from_spec(check_spec)
check_spec.loader.exec_module(checker)


class SetupTests(unittest.TestCase):
    def test_readiness_cannot_report_tls_success_for_plain_http_or_url_credentials(self):
        for url in ["http://example.test", "https://user:password@example.test"]:
            with self.assertRaises(ValueError):
                checker.probe(url, "password", "ses_test")

    def test_reconfigure_preserves_credentials_and_provider_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "runtime"
            workspace = Path(directory) / "project"
            binary = Path(directory) / "opencode"
            unit = setup.configure(root, workspace, binary, 4096, "test-key", "https://provider.invalid/v1", "model-a")
            secret = (root / "password").read_text()
            config = root / "config/opencode/opencode.json"
            config.write_text('{"user":"custom configuration"}')
            changed = setup.configure(root, workspace, binary, 8000, "", "https://other.invalid/v1", "model-b",
                                      hostname="10.71.1.34")
            self.assertEqual((root / "password").read_text(), secret)
            self.assertEqual(config.read_text(), '{"user":"custom configuration"}')
            self.assertIn("127.0.0.1", unit)
            self.assertIn("--hostname 10.71.1.34 --port 8000", changed)
            self.assertNotIn("test-key", unit)
            self.assertEqual((root / "server.env").stat().st_mode & 0o777, 0o600)
            self.assertEqual((root / "password").stat().st_mode & 0o777, 0o600)

    def test_invalid_bind_address_cannot_inject_a_service_directive(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "runtime"
            with self.assertRaises(ValueError):
                setup.configure(root, Path(directory) / "project", Path(directory) / "opencode",
                                8000, "test-key", "https://provider.invalid/v1", "model-a",
                                hostname="127.0.0.1\nExecStart=/bin/false")
            self.assertFalse(root.exists())
