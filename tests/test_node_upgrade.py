"""Upgrade convergence, active-job protection and rollback without touching a Mac."""
import hashlib
import json
from pathlib import Path
import plistlib
import sqlite3
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.node_agent.upgrade import LABEL, LEGACY, Upgrade
from src.node_agent import bootstrap


class NodeUpgradeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.calls = []
        self.loaded = {LABEL, LEGACY}
        self.fail_bootstrap = False
        self.connected = True
        self.updater = Upgrade(self.home, runner=self.run_launchctl, probe=self.health, wait_seconds=0)
        self.updater.config.parent.mkdir(parents=True)
        self.doc = {'node_id': 'test-mac', 'execution_mode': 'trusted_full', 'execution_revision': 1,
                    'projects': {'project': {'enabled': True, 'secret': 'test-only-key-' * 4}}}
        self.updater.config.write_text(json.dumps(self.doc))
        self.updater.config.chmod(0o600)
        self.updater.plist.parent.mkdir(parents=True)
        self.old_plist = plistlib.dumps({'Label': LABEL, 'ProgramArguments': ['/test/python', '-m', 'src.node_agent'],
            'EnvironmentVariables': {'EXISTING_ACCOUNT_ENV': 'retained'}})
        self.updater.plist.write_bytes(self.old_plist)
        self.old_legacy = plistlib.dumps({'Label': LEGACY, 'ProgramArguments': ['/test/python', 'link.py']})
        self.updater.legacy.write_bytes(self.old_legacy)
        self.files = {'src/__init__.py': '', 'src/node_agent/__init__.py': '',
                      'src/node_agent/__main__.py': 'pass\n'}
        self.revision = hashlib.sha256(json.dumps(self.files, sort_keys=True).encode()).hexdigest()[:24]
        self.urls = ['https://internal.example/poll', 'https://public.example/poll']

    def tearDown(self):
        self.tmp.cleanup()

    def run_launchctl(self, args, **kwargs):
        self.calls.append(args)
        if Path(args[0]).name == 'lsregister':
            self.assertEqual(args[1:], ['-f', str(self.updater.app)])
            self.assertTrue(self.updater.info.is_file())
            return SimpleNamespace(returncode=0)
        action = args[1]
        if action == 'print':
            return SimpleNamespace(returncode=0 if args[2].split('/')[-1] in self.loaded else 1)
        if action == 'bootout':
            self.loaded.discard(args[2].split('/')[-1])
        elif action == 'bootstrap':
            spec = plistlib.loads(Path(args[3]).read_bytes())
            if self.fail_bootstrap and spec.get('EnvironmentVariables', {}).get('CODE_ANYWHERE_NODE_RELEASE'):
                self.fail_bootstrap = False
                raise subprocess.CalledProcessError(1, args)
            self.loaded.add(spec['Label'])
        else:
            raise AssertionError(args)
        return SimpleNamespace(returncode=0)

    def health(self):
        spec = plistlib.loads(self.updater.plist.read_bytes())
        return {'node_id': 'test-mac',
                'runtime_release': spec.get('EnvironmentVariables', {}).get('CODE_ANYWHERE_NODE_RELEASE'),
                'connection': {'state': 'connected' if self.connected else 'reconnecting', 'last_success': time.time()}}

    def install(self):
        return self.updater.install('test-mac', self.urls, self.files, self.revision)

    def test_migration_has_one_named_service_and_preserves_identity_and_grants(self):
        self.assertEqual(self.install()['status'], 'installed')
        doc = json.loads(self.updater.config.read_text())
        self.assertEqual({k: doc[k] for k in self.doc}, self.doc)
        self.assertEqual(doc['outbound_urls'], self.urls)
        self.assertEqual(self.loaded, {LABEL})
        self.assertFalse(self.updater.legacy.exists())
        spec = plistlib.loads(self.updater.plist.read_bytes())
        self.assertEqual(Path(spec['ProgramArguments'][0]).name, 'Code Anywhere Node Agent')
        self.assertEqual(spec['EnvironmentVariables']['EXISTING_ACCOUNT_ENV'], 'retained')
        self.assertEqual(self.updater.config.stat().st_mode & 0o077, 0)

    def test_second_identical_install_does_not_restart_or_rewrite_service(self):
        self.install()
        before = self.updater.plist.stat().st_mtime_ns
        self.calls.clear()
        self.assertEqual(self.install()['status'], 'unchanged')
        self.assertEqual(self.updater.plist.stat().st_mtime_ns, before)
        self.assertTrue(all(call[1] == 'print' for call in self.calls))

    def test_later_management_upgrade_preserves_named_single_service(self):
        self.install()
        release = self.updater.root / 'releases/later-release'
        with patch('pathlib.Path.home', return_value=self.home), patch('platform.system', return_value='Darwin'), \
                patch('subprocess.run', side_effect=self.run_launchctl), \
                patch.object(bootstrap, 'health', return_value={'node_id': 'test-mac'}):
            bootstrap.service(release, 'test-mac')
        spec = plistlib.loads(self.updater.plist.read_bytes())
        self.assertEqual(spec['ProgramArguments'], [str(self.updater.wrapper)])
        self.assertEqual(spec['EnvironmentVariables']['CODE_ANYWHERE_NODE_RELEASE'], 'later-release')
        self.assertEqual(spec['EnvironmentVariables']['EXISTING_ACCOUNT_ENV'], 'retained')

    def test_bootstrap_failure_restores_original_services_and_config(self):
        before = self.updater.config.read_bytes()
        self.fail_bootstrap = True
        with self.assertRaises(subprocess.CalledProcessError):
            self.install()
        self.assertEqual(self.updater.config.read_bytes(), before)
        self.assertEqual(self.updater.plist.read_bytes(), self.old_plist)
        self.assertEqual(self.updater.legacy.read_bytes(), self.old_legacy)
        self.assertEqual(self.loaded, {LABEL, LEGACY})
        self.assertTrue(json.loads((self.updater.root / 'upgrade-result.json').read_text())['rolled_back'])

    def test_successful_bootstrap_without_verified_connection_is_rolled_back(self):
        self.connected = False
        with self.assertRaisesRegex(RuntimeError, 'verified HTTPS'):
            self.install()
        self.assertEqual(self.loaded, {LABEL, LEGACY})
        self.assertEqual(json.loads(self.updater.config.read_text()), self.doc)

    def test_running_job_refuses_upgrade_before_stopping_services(self):
        state = self.updater.root / 'state'
        state.mkdir(parents=True)
        with sqlite3.connect(state / 'jobs.sqlite3') as db:
            db.execute('CREATE TABLE job(status TEXT)')
            db.execute("INSERT INTO job VALUES('running')")
        with self.assertRaisesRegex(RuntimeError, 'running jobs'):
            self.install()
        self.assertFalse(self.calls)
        self.assertEqual(self.loaded, {LABEL, LEGACY})

    def test_wrong_identity_and_corrupt_bundle_leave_existing_services(self):
        with self.assertRaisesRegex(RuntimeError, 'identity'):
            self.updater.install('other-mac', self.urls, self.files, self.revision)
        with self.assertRaisesRegex(ValueError, 'checksum'):
            self.updater.install('test-mac', self.urls, self.files, 'bad')
        self.assertFalse(self.calls)
        self.assertEqual(self.loaded, {LABEL, LEGACY})


if __name__ == '__main__':
    unittest.main()
