import hashlib
import importlib.util
import io
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location('certificate_sync', Path(__file__).parents[1] / 'scripts/opencode-sync-certificate.py')
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)


class CertificateSyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def certificate(self):
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '30',
            '-subj', '/CN=private.example', '-addext', 'subjectAltName=DNS:private.example',
            '-keyout', str(self.root / 'server.key'), '-out', str(self.root / 'ssl.chain.crt')],
            check=True, capture_output=True)

    def test_real_certificate_checks_trust_hostname_validity_and_matching_key(self):
        self.certificate()
        fingerprint = sync.validate(self.root, 'private.example', ca_file=self.root / 'ssl.chain.crt')
        self.assertEqual(len(fingerprint), 64)
        with self.assertRaises(subprocess.CalledProcessError):
            sync.validate(self.root, 'other.example', ca_file=self.root / 'ssl.chain.crt')
        subprocess.run(['openssl', 'genpkey', '-algorithm', 'RSA', '-out', str(self.root / 'server.key')],
                       check=True, capture_output=True)
        with self.assertRaisesRegex(ValueError, 'do not match'):
            sync.validate(self.root, 'private.example', ca_file=self.root / 'ssl.chain.crt')

    def test_archive_paths_cannot_write_outside_the_private_staging_directory(self):
        package = self.root / 'certificate.tar'
        with tarfile.open(package, 'w') as archive:
            for name in ('../../ssl.chain.crt', '/absolute/server.key'):
                value = b'fixture';member = tarfile.TarInfo(name);member.size = len(value)
                archive.addfile(member, io.BytesIO(value))
        destination = self.root / 'staging';destination.mkdir()
        sync.unpack(package, destination)
        self.assertEqual(sorted(p.name for p in destination.iterdir()), ['server.key', 'ssl.chain.crt'])
        self.assertEqual((destination / 'server.key').stat().st_mode & 0o077, 0)

    def test_duplicate_or_symlink_members_are_rejected(self):
        package = self.root / 'certificate.tar'
        with tarfile.open(package, 'w') as archive:
            member = tarfile.TarInfo('server.key');member.type = tarfile.SYMTYPE;member.linkname = '/other'
            archive.addfile(member)
        with self.assertRaises(ValueError):
            sync.unpack(package, self.root)

    def test_failed_nginx_validation_restores_previous_certificate_pointer(self):
        staging = self.root / 'new';staging.mkdir()
        for name in ('server.key', 'ssl.chain.crt'):
            (staging / name).write_text('fixture')
        target = self.root / 'installed';target.mkdir();old = target / 'old';old.mkdir()
        (target / 'current').symlink_to(old)
        failed = False
        def command(args, **kwargs):
            nonlocal failed
            args = args[2:]
            if args[0] == 'readlink':
                return SimpleNamespace(stdout=str((target / 'current').readlink()).encode())
            if args[:2] == ['install', '-d']:
                Path(args[-1]).mkdir(parents=True, exist_ok=True)
            elif args[0] == 'install':
                shutil.copyfile(args[-2], args[-1])
            elif args[0] == 'ln':
                Path(args[-1]).symlink_to(args[-2])
            elif args[0] == 'mv':
                Path(args[-2]).replace(args[-1])
            elif args == ['/test/nginx', '-t'] and not failed:
                failed = True
                raise subprocess.CalledProcessError(1, args)
            return SimpleNamespace(stdout=b'')
        with patch.object(sync, 'run', side_effect=command):
            with self.assertRaises(subprocess.CalledProcessError):
                sync.activate(staging, target, 'fingerprint', 'private.example', '127.0.0.1', '/test/nginx')
        self.assertEqual((target / 'current').readlink(), old)

    def test_identical_certificate_does_not_reload_nginx(self):
        staging = self.root / 'staging';staging.mkdir();(staging / 'ssl.chain.crt').write_bytes(b'fixture')
        revision = hashlib.sha256(b'fixture').hexdigest()[:24]
        target = self.root / 'installed'
        with patch.object(sync, 'run', return_value=SimpleNamespace(stdout=str(target / 'releases' / revision).encode())) as command, \
                patch.object(sync, 'served', return_value='fingerprint'):
            self.assertFalse(sync.activate(staging, target, 'fingerprint', 'private.example', '127.0.0.1', '/test/nginx'))
        self.assertEqual(command.call_count, 1)


if __name__ == '__main__':
    unittest.main()
