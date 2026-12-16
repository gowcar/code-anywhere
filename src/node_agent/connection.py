"""Guardian-owned SSH enrollment with explicit host-key verification."""
from __future__ import annotations

import asyncio
import base64
import hashlib
from pathlib import Path
import re

from .errors import NodeProvisionError, NodeUnavailable
from .registry import SSH_HOST

SSH_USER = re.compile(r'[A-Za-z_][A-Za-z0-9_.-]{0,63}\Z')


def transport(node):
    return node.get('ssh_connection') or node['ssh_host']


def ssh_argv(connection):
    args = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
            '-o', 'ConnectTimeout=8', '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=2']
    if isinstance(connection, str):
        if not SSH_HOST.fullmatch(connection):
            raise ValueError('请输入单个 SSH 连接名。')
        return [*args, connection]
    if (not isinstance(connection, dict) or not SSH_HOST.fullmatch(connection.get('host', ''))
            or not SSH_USER.fullmatch(connection.get('user', ''))
            or type(connection.get('port')) is not int or not 1 <= connection['port'] <= 65535):
        raise ValueError('请输入有效的 SSH 用户、主机和端口。')
    for key in ('identity_file', 'known_hosts'):
        if not Path(connection.get(key, '')).is_absolute():
            raise ValueError('SSH 身份文件未就绪，请重新接入。')
    return [*args, '-i', connection['identity_file'], '-o', 'IdentitiesOnly=yes',
            '-o', 'UserKnownHostsFile=' + connection['known_hosts'],
            '-p', str(connection['port']), '-l', connection['user'], connection['host']]


async def command(*args, timeout=10):
    process = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE,
                                                  stderr=asyncio.subprocess.DEVNULL)
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout)
        if process.returncode:
            raise NodeProvisionError('ssh_setup')
        return output.decode().strip()
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


class Enrollment:
    def __init__(self, root):
        self.root = Path(root)

    def directory(self, operation):
        if not re.fullmatch('[a-f0-9]{32}', operation):
            raise ValueError('Invalid enrollment operation')
        return self.root / operation

    async def public_key(self, operation):
        root = self.directory(operation)
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        key = root / 'identity'
        if not key.exists():
            await command('ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C',
                          'code-anywhere-node-' + operation[:12], '-f', str(key))
        public = key.with_suffix('.pub')
        if not public.exists():
            public.write_text(await command('ssh-keygen', '-y', '-f', str(key)) + '\n')
        return public.read_text().strip()

    def connection(self, operation, user, host, port):
        root = self.directory(operation)
        result = {'user': user, 'host': host, 'port': port,
                  'identity_file': str(root / 'identity'), 'known_hosts': str(root / 'known_hosts')}
        ssh_argv(result)
        return result

    async def scan(self, connection):
        ssh_argv(connection)
        try:
            output = await command('ssh-keyscan', '-T', '5', '-p', str(connection['port']),
                                   '-t', 'ed25519', connection['host'], timeout=8)
        except (NodeProvisionError, TimeoutError):
            raise NodeUnavailable(connection['host']) from None
        name = (f"[{connection['host']}]:{connection['port']}" if connection['port'] != 22 else connection['host'])
        lines, fingerprints = [], []
        for line in output.splitlines():
            parts = line.split()
            if len(parts) != 3 or parts[1] != 'ssh-ed25519':
                continue
            raw = base64.b64decode(parts[2], validate=True)
            fingerprint = 'SHA256:' + base64.b64encode(hashlib.sha256(raw).digest()).decode().rstrip('=')
            if fingerprint not in fingerprints:
                fingerprints.append(fingerprint)
                lines.append(name + ' ssh-ed25519 ' + parts[2])
        if not lines:
            raise NodeProvisionError('ssh_setup')
        return {'host_keys': '\n'.join(lines) + '\n', 'fingerprints': fingerprints}

    def trust(self, connection, host_keys):
        ssh_argv(connection)
        path = Path(connection['known_hosts'])
        path.write_text(host_keys)
        path.chmod(0o600)


def authorize_command(public_key):
    """One portable, idempotent command; it contains only a public key."""
    import shlex
    source = ('from pathlib import Path; p=Path.home()/".ssh"; p.mkdir(mode=0o700,exist_ok=True); '
              'p.chmod(0o700); f=p/"authorized_keys"; s=f.read_text() if f.exists() else ""; '
              f'k={public_key!r}; f.write_text(s+("" if s.endswith("\\n") or not s else "\\n")+k+"\\n") '
              'if k not in s.splitlines() else None; f.chmod(0o600); print("SSH public key ready")')
    return 'python3 -c ' + shlex.quote(source)
