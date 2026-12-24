import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("opencode_setup", Path(__file__).parents[1] / "scripts/setup-opencode.py")
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)
check_spec = importlib.util.spec_from_file_location("opencode_check", Path(__file__).parents[1] / "scripts/opencode-check-internal.py")
checker = importlib.util.module_from_spec(check_spec)
check_spec.loader.exec_module(checker)
bridge_spec = importlib.util.spec_from_file_location("opencode_bridge_setup", Path(__file__).parents[1] / "scripts/setup-opencode-bridge.py")
bridge = importlib.util.module_from_spec(bridge_spec)
bridge_spec.loader.exec_module(bridge)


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
            discovery = json.loads(config.read_text())["mcp"]["servers"]["ca_nodes"]
            self.assertEqual(discovery["type"], "local")
            self.assertFalse(discovery["codemode"])
            self.assertTrue(Path(discovery["command"][0]).is_file())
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

    def test_portable_bridge_setup_is_read_only_in_check_mode_and_preserves_existing_seeds(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_dir, state_dir, unit_dir = (root / part for part in ('config', 'state', 'units'))
            options = {'workspace': root / 'projects', 'url': 'http://127.0.0.1:4096',
                       'public_url': 'https://code.example.test', 'password_file': root / 'password'}
            bridge.configure(config_dir, state_dir, unit_dir, **options, check_only=True)
            self.assertEqual(list(root.iterdir()), [])
            bridge.configure(config_dir, state_dir, unit_dir, **options)
            threads = config_dir / 'threads.json'
            settings = json.loads(threads.read_text())
            self.assertEqual(settings['project_roots'], [str(options['workspace'])])
            settings['threads'].append({'session_id': 'ses_existing', 'brain': {'path': '/workspace/recon/PROGRESS.md'}})
            threads.write_text(json.dumps(settings))
            bridge.configure(config_dir, state_dir, unit_dir, **options)
            self.assertEqual(json.loads(threads.read_text()), settings)
            self.assertEqual(threads.stat().st_mode & 0o777, 0o600)
            project = json.loads((config_dir / 'projects.json').read_text())
            self.assertEqual(project['threads_config'], str(threads))
            unit = unit_dir / (bridge.RUNTIME + '.d') / bridge.DROP_IN
            self.assertIn('CODE_ANYWHERE_OPENCODE_STATE=' + project['bridge_state'], unit.read_text())

    def test_portable_bridge_refuses_to_replace_a_different_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            drop_in = root / 'units' / (bridge.RUNTIME + '.d')
            drop_in.mkdir(parents=True)
            existing = drop_in / '20-custom.conf'
            existing.write_text('[Service]\nEnvironment=CODE_ANYWHERE_OPENCODE_URL=http://127.0.0.1:8080\n')
            with self.assertRaisesRegex(ValueError, 'Existing OpenCode service settings'):
                bridge.configure(root / 'config', root / 'state', root / 'units',
                                 workspace=root / 'projects', url='http://127.0.0.1:4096',
                                 public_url='http://127.0.0.1:4096', password_file=root / 'password')
            self.assertFalse((root / 'config').exists())
            self.assertIn('8080', existing.read_text())
