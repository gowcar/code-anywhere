"""Transactional, repeatable upgrade of an already-paired macOS Node Agent."""
import argparse
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shlex
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.parse
import uuid
import zlib


LABEL = 'im.sxf.code-anywhere.node-agent'
LEGACY = 'im.sxf.code-anywhere.node-link'
NAME = 'Code Anywhere Node Agent'


def write(path, data, mode=0o600):
    path = Path(path)
    if path.exists() and path.read_bytes() == data and path.stat().st_mode & 0o777 == mode:
        return
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix='.' + path.name, dir=path.parent)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class Upgrade:
    def __init__(self, home=None, *, runner=None, probe=None, wait_seconds=55):
        self.home = Path(home or Path.home())
        self.root = self.home / '.local/share/code-anywhere/node-agent'
        self.config = self.home / '.config/code-anywhere/node-agent.json'
        self.plist = self.home / 'Library/LaunchAgents' / (LABEL + '.plist')
        self.legacy = self.plist.with_name(LEGACY + '.plist')
        self.app = self.home / 'Applications' / (NAME + '.app')
        self.wrapper = self.app / 'Contents/MacOS' / NAME
        self.info = self.app / 'Contents/Info.plist'
        self.domain = 'gui/' + str(os.getuid())
        self.runner = runner or subprocess.run
        self.probe = probe or self.health
        self.wait_seconds = wait_seconds

    def command(self, *args, check=True):
        return self.runner(['launchctl', *args], check=check, capture_output=True, timeout=10)

    def loaded(self, label):
        return self.command('print', self.domain + '/' + label, check=False).returncode == 0

    def stop(self, label):
        if self.loaded(label):
            self.command('bootout', self.domain + '/' + label)

    def start(self, path):
        self.command('bootstrap', self.domain, str(path))

    def health(self):
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(2)
                client.connect(str(self.home / '.local/run/code-anywhere/node.sock'))
                request = {'id': uuid.uuid4().hex, 'method': 'node.health', 'params': {}}
                client.sendall((json.dumps(request) + '\n').encode())
                reply = json.loads(client.makefile('rb').readline(65536))
                return reply.get('result', {}) if reply.get('id') == request['id'] else {}
        except (OSError, ValueError):
            return {}

    def ready(self, node, revision):
        result = self.probe()
        state = result.get('connection', {})
        return (result.get('node_id') == node and result.get('runtime_release') == revision
                and state.get('state') == 'connected'
                and 0 <= time.time() - state.get('last_success', 0) < 45)

    def idle(self):
        path = self.root / 'state/jobs.sqlite3'
        if path.exists():
            with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True) as db:
                if db.execute("SELECT 1 FROM job WHERE status='running' LIMIT 1").fetchone():
                    raise RuntimeError('Node has running jobs; retry after they finish')

    def install(self, node, urls, files, revision):
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        with (self.root / 'upgrade.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return self._install(node, urls, files, revision)

    def _install(self, node, urls, files, revision):
        if not self.config.is_file() or self.config.stat().st_mode & 0o077:
            raise RuntimeError('Use the account owning the existing owner-only Node configuration')
        doc = json.loads(self.config.read_text())
        if doc.get('node_id') != node:
            raise RuntimeError('Paired Node identity differs; nothing was changed')
        if not any(g.get('enabled') and len(g.get('secret', '')) >= 32 for g in doc.get('projects', {}).values()):
            raise RuntimeError('No enabled paired grant; nothing was changed')
        if not urls:
            raise ValueError('An HTTPS Node endpoint is required')
        for url in urls:
            parsed = urllib.parse.urlsplit(url)
            if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
                raise ValueError('Node endpoints must be HTTPS without credentials')
        raw = json.dumps(files, sort_keys=True).encode()
        if hashlib.sha256(raw).hexdigest()[:24] != revision:
            raise ValueError('Node release checksum differs')
        release = self.root / 'releases' / revision
        for name, source in files.items():
            relative = Path(name)
            if relative.is_absolute() or '..' in relative.parts or not name.endswith('.py'):
                raise ValueError('Invalid Node release member')
            compile(source, name, 'exec')
        for name, source in files.items():
            write(release / name, source.encode())

        old = plistlib.loads(self.plist.read_bytes()) if self.plist.exists() else {}
        desired = dict(old)
        desired.update(Label=LABEL, ProgramArguments=[str(self.wrapper)],
                       WorkingDirectory=str(release), RunAtLoad=True, KeepAlive=True,
                       ThrottleInterval=5, Umask=63,
                       StandardOutPath=str(self.root / 'state/daemon.log'),
                       StandardErrorPath=str(self.root / 'state/daemon-error.log'),
                       AssociatedBundleIdentifiers=[LABEL])
        desired.pop('Program', None)
        desired['EnvironmentVariables'] = {**old.get('EnvironmentVariables', {}),
            'PYTHONPATH': str(release), 'PYTHONUNBUFFERED': '1', 'CODE_ANYWHERE_NODE_RELEASE': revision}
        wrapper = ('#!/bin/sh\nexec ' + shlex.join([sys.executable, '-m', 'src.node_agent', 'daemon',
            '--config', str(self.config), '--state', str(self.root / 'state'),
            '--socket', str(self.home / '.local/run/code-anywhere/node.sock')]) + '\n').encode()
        info = plistlib.dumps({'CFBundleIdentifier': LABEL, 'CFBundleName': NAME, 'CFBundleDisplayName': NAME,
            'CFBundleExecutable': NAME, 'CFBundlePackageType': 'APPL', 'CFBundleVersion': '1',
            'CFBundleShortVersionString': '1.0', 'LSUIElement': True, 'CodeAnywhereRelease': revision})
        wanted_config = {**doc, 'outbound_urls': list(dict.fromkeys(urls))}
        changes = {self.config: (json.dumps(wanted_config, ensure_ascii=False, indent=2).encode() + b'\n', 0o600),
                   self.plist: (plistlib.dumps(desired), 0o600), self.wrapper: (wrapper, 0o700),
                   self.info: (info, 0o600)}
        unchanged = all(p.exists() and p.read_bytes() == value[0] for p, value in changes.items())
        if unchanged and self.loaded(LABEL) and not self.loaded(LEGACY) and not self.legacy.exists() and self.ready(node, revision):
            return {'status': 'unchanged', 'node_id': node, 'release': revision, 'service': LABEL}

        self.idle()
        paths = [*changes, self.legacy]
        before = {p: (p.read_bytes(), p.stat().st_mode & 0o777) if p.exists() else None for p in paths}
        active = {label: self.loaded(label) for label in (LABEL, LEGACY)}
        backup = self.root / 'backups' / (time.strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:8])
        for index, (path, value) in enumerate(before.items()):
            if value is not None:
                write(backup / str(index), value[0])
        write(backup / 'manifest.json', json.dumps([str(p) for p in paths]).encode())
        changed = False
        try:
            # The existing grants and job database are retained. No active job is stopped.
            changed = True
            self.stop(LEGACY)
            self.stop(LABEL)
            for path, (data, mode) in changes.items():
                write(path, data, mode)
            (self.root / 'state').mkdir(parents=True, exist_ok=True, mode=0o700)
            register = Path('/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister')
            if register.exists():
                self.runner([str(register), '-f', str(self.app)], capture_output=True, timeout=10, check=True)
            self.start(self.plist)
            deadline = time.monotonic() + self.wait_seconds
            while not self.ready(node, revision):
                if time.monotonic() >= deadline:
                    raise RuntimeError('Updated Agent did not establish a verified HTTPS connection')
                time.sleep(.25)
            self.legacy.unlink(missing_ok=True)
            return {'status': 'installed', 'node_id': node, 'release': revision, 'service': LABEL}
        except BaseException:
            if changed:
                rollback_errors = []
                try:
                    self.stop(LABEL)
                except Exception as exc:
                    rollback_errors.append(type(exc).__name__)
                for path, value in before.items():
                    try:
                        if value is None:
                            path.unlink(missing_ok=True)
                        else:
                            write(path, *value)
                    except Exception as exc:
                        rollback_errors.append(type(exc).__name__)
                for label, path in ((LABEL, self.plist), (LEGACY, self.legacy)):
                    if active[label] and not self.loaded(label):
                        try:
                            self.start(path)
                        except Exception as exc:
                            rollback_errors.append(type(exc).__name__)
                write(self.root / 'upgrade-result.json', json.dumps({'status': 'failed',
                    'rolled_back': not rollback_errors, 'rollback_errors': rollback_errors}).encode())
            raise


def main(payload, revision):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--node', required=True)
    parser.add_argument('--url', action='append', required=True)
    args = parser.parse_args()
    if sys.platform != 'darwin' or sys.version_info < (3, 10):
        raise SystemExit('This installer requires macOS and Python 3.10+')
    files = json.loads(zlib.decompress(base64.b64decode(payload)))
    updater = Upgrade()
    result = updater.install(args.node, args.url, files, revision)
    write(updater.root / 'upgrade-result.json', json.dumps(result).encode())
    print('Code Anywhere Node Agent: ' + result['status'] + '; HTTPS connection verified.')
    print('One background service; existing identity, grants, files and job history preserved.')
