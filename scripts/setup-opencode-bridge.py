#!/usr/bin/env python3
"""Connect a running OpenCode v2 server to an installed Code Anywhere."""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.config import PROCESS_STATE_DIR
from src.node_agent.registry import private_json
from src.opencode.client import OpenCodeClient

DROP_IN = '45-open-code-v2.conf'
RUNTIME = 'code-anywhere-runtime.service'


def validate_url(url: str) -> str:
    value = urlsplit(url)
    if (value.scheme not in {'http', 'https'} or not value.hostname or value.username is not None
            or value.password is not None or value.path not in {'', '/'} or value.query or value.fragment):
        raise ValueError('Supply an HTTP(S) server origin without credentials or a path')
    if value.scheme == 'http' and value.hostname not in {'127.0.0.1', '::1', 'localhost'}:
        raise ValueError('Use HTTPS for a non-loopback server origin')
    return url.rstrip('/')


def quote_environment(value: str) -> str:
    if any(character in value for character in '\r\n\0'):
        raise ValueError('A systemd setting contains an invalid character')
    return value.replace('%', '%%').replace('\\', '\\\\').replace('"', '\\"')


def write_drop_in(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as candidate:
        temporary = Path(candidate.name)
        try:
            candidate.write(content)
            candidate.flush()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def configure(config_dir: Path, state_dir: Path, unit_dir: Path | None, *, workspace: Path, url: str,
              public_url: str, password_file: Path, check_only=False) -> None:
    threads_file = config_dir / 'threads.json'
    bridge_database = state_dir / 'opencode-work.sqlite3'
    settings = {
        threads_file: {'state': str(state_dir / 'opencode-threads.sqlite3'), 'public_url': public_url,
                       'project_roots': [str(workspace)], 'threads': []},
        config_dir / 'projects.json': {'workspace_root': str(workspace), 'url': url, 'public_url': public_url,
                                          'password_file': str(password_file), 'bridge_state': str(bridge_database),
                                          'threads_config': str(threads_file)},
    }
    env = {
        'URL': url, 'PASSWORD_FILE': str(password_file), 'STATE': str(bridge_database),
        'THREADS_CONFIG': str(threads_file), 'PUBLIC_URL': public_url,
    }
    drop_dir = unit_dir / (RUNTIME + '.d') if unit_dir else None
    target = drop_dir / DROP_IN if drop_dir else None
    unit = '[Service]\n' + ''.join(f'Environment="CODE_ANYWHERE_OPENCODE_{key}={quote_environment(value)}"\n'
                                   for key, value in env.items())
    for sibling in drop_dir.glob('*.conf') if drop_dir else ():
        if sibling != target and 'CODE_ANYWHERE_OPENCODE_' in sibling.read_text():
            raise ValueError(f'Existing OpenCode service settings are managed in {sibling}')
    if target and target.exists() and target.read_text() != unit:
        raise ValueError(f'Existing settings differ in {target}; review it before changing the connection')
    for path, desired in settings.items():
        if not path.exists():
            continue
        if path.stat().st_mode & 0o077:
            raise ValueError(f'Expected owner-only permissions on {path}')
        current = json.loads(path.read_text())
        if any(current.get(key) != value for key, value in desired.items() if key != 'threads'):
            raise ValueError(f'Existing settings differ in {path}; review it before changing the connection')
    if check_only:
        return
    workspace.mkdir(parents=True, exist_ok=True)
    for path, desired in settings.items():
        if not path.exists():
            private_json(path, desired)
    if target and not target.exists():
        write_drop_in(target, unit)


async def probe(url: str, password: str) -> None:
    async with OpenCodeClient(url, password) as client:
        page = await client.request('GET', '/api/session', params={'limit': '1'}, timeout=5)
        if not isinstance(page, dict) or not isinstance(page.get('data'), list):
            raise ValueError('The server did not return the OpenCode v2 session API')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace-root', type=Path, required=True, help='Directory whose child projects can sync to Telegram')
    parser.add_argument('--url', default='http://127.0.0.1:4096')
    parser.add_argument('--public-url', help='Optional HTTPS Web origin for client links')
    parser.add_argument('--password-file', type=Path, default=Path.home() / '.local/share/code-anywhere/opencode/work/password')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--check', action='store_true', help='Probe API and inspect settings without writing files')
    action.add_argument('--restart', action='store_true', help='Reload systemd and restart only Runtime after configuration')
    args = parser.parse_args()
    darwin = platform.system() == 'Darwin'
    if darwin and args.restart:
        parser.error('Use launchctl to reload the generated macOS Runtime job')
    if not darwin and platform.system() != 'Linux':
        parser.error('Supported hosts are macOS and Linux')
    try:
        url = validate_url(args.url)
        public_url = validate_url(args.public_url) if args.public_url else url
        password_file = args.password_file.expanduser().resolve()
        if password_file.stat().st_mode & 0o077:
            raise ValueError('The OpenCode password file must be owner-only')
        asyncio.run(probe(url, password_file.read_text().strip()))
        configure(Path.home() / '.config/code-anywhere', PROCESS_STATE_DIR.expanduser().resolve(),
                  None if darwin else Path.home() / '.config/systemd/user', workspace=args.workspace_root.expanduser().resolve(),
                  url=url, public_url=public_url, password_file=password_file, check_only=args.check)
    except (ValueError, OSError, RuntimeError, TimeoutError) as exc:
        parser.error(str(exc))
    if args.restart:
        subprocess.run(['systemctl', '--user', 'daemon-reload'], check=True)
        subprocess.run(['systemctl', '--user', 'restart', RUNTIME], check=True)
    print('OpenCode v2 API verified. ' + ('Configuration check passed.' if args.check else 'Telegram bridge configured.'))


if __name__ == '__main__':
    main()
