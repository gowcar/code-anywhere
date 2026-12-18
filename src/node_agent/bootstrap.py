"""Standalone, finite Guardian SSH provisioning protocol; no model-controlled shell."""
from __future__ import annotations

import ctypes
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid


class Failure(Exception):
    def __init__(self, code):
        self.code = code


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.ca-config-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as output:
            json.dump(data, output, ensure_ascii=False, indent=2)
            output.write('\n')
            output.flush()
            os.fsync(output.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def config_path():
    return Path.home() / '.config/code-anywhere/node-agent.json'


def config():
    path = config_path()
    if not path.exists():
        return {}
    if path.stat().st_mode & 0o077:
        raise Failure('permissions')
    return json.loads(path.read_text())


def identity():
    raw = ''
    if platform.system() == 'Linux':
        raw = Path('/etc/machine-id').read_text().strip()
    elif platform.system() == 'Darwin':
        result = subprocess.run(['/usr/sbin/ioreg', '-rd1', '-c', 'IOPlatformExpertDevice'],
                                capture_output=True, text=True, timeout=5, check=True)
        found = re.search(r'"IOPlatformUUID"\s*=\s*"([^"]+)"', result.stdout)
        if found:
            raw = found[1]
    else:
        raise Failure('platform')
    if not raw:
        raise Failure('identity')
    return hashlib.sha256((raw + ':' + str(Path.home())).encode()).hexdigest()


def workspace(value):
    if not isinstance(value, str) or not value.strip() or '\x00' in value or '\n' in value:
        raise Failure('scope')
    path = Path(value).expanduser()
    if not path.is_absolute() or '..' in path.parts:
        raise Failure('scope')
    path = path.resolve()
    if path in {Path('/'), Path.home().resolve()} or path.is_relative_to(Path.home() / '.config/code-anywhere'):
        raise Failure('scope')
    return path


def health():
    path = Path.home() / '.local/run/code-anywhere/node.sock'
    request = {'id': uuid.uuid4().hex, 'method': 'node.health', 'params': {}}
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(2)
        connection.connect(str(path))
        connection.sendall((json.dumps(request) + '\n').encode())
        data = b''
        while b'\n' not in data and len(data) < 8192:
            chunk = connection.recv(8192)
            if not chunk:
                raise Failure('service')
            data += chunk
    reply = json.loads(data)
    if reply.get('id') != request['id'] or 'error' in reply:
        raise Failure('service')
    return reply['result']


def inspect(request):
    doc = config()
    value = request.get('workspace_root', '~/workspace')
    root = workspace(value) if value is not None else None
    return {'identity': identity(), 'node_id': doc.get('node_id'), 'home': str(Path.home()),
            'execution_mode': doc.get('execution_mode', 'project'),
            'execution_revision': doc.get('execution_revision', 0),
            'hostname': socket.gethostname(), 'system': platform.system(),
            'workspace_root': str(root) if root is not None else None, 'shell_sandbox': platform.system() == 'Darwin' and
            Path('/usr/bin/sandbox-exec').is_file()}


def idle():
    path = Path.home() / '.local/share/code-anywhere/node-agent/state/jobs.sqlite3'
    if path.exists():
        with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True) as db:
            if db.execute("SELECT 1 FROM job WHERE status='running' LIMIT 1").fetchone():
                raise Failure('busy')


def service(release, node_id):
    home = Path.home()
    state = home / '.local/share/code-anywhere/node-agent/state'
    sock = home / '.local/run/code-anywhere/node.sock'
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    sock.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    command = [sys.executable, '-m', 'src.node_agent', 'daemon', '--config', str(config_path()),
               '--state', str(state), '--socket', str(sock)]
    if platform.system() == 'Darwin':
        label = 'im.sxf.code-anywhere.node-agent'
        path = home / 'Library/LaunchAgents' / (label + '.plist')
        path.parent.mkdir(parents=True, exist_ok=True)
        spec = {'Label': label, 'ProgramArguments': command,
                'EnvironmentVariables': {'PYTHONPATH': str(release), 'PYTHONUNBUFFERED': '1'},
                'WorkingDirectory': str(release), 'RunAtLoad': True, 'KeepAlive': True,
                'ThrottleInterval': 5, 'Umask': 63,
                'StandardOutPath': str(state / 'daemon.log'), 'StandardErrorPath': str(state / 'daemon-error.log')}
        if path.exists():
            previous = plistlib.loads(path.read_bytes())
            if previous.get('EnvironmentVariables', {}).get('CODE_ANYWHERE_NODE_RELEASE'):
                # Preserve the named single-service application on later management upgrades.
                spec = {**previous, 'WorkingDirectory': str(release),
                        'EnvironmentVariables': {**previous.get('EnvironmentVariables', {}),
                            'PYTHONPATH': str(release), 'CODE_ANYWHERE_NODE_RELEASE': release.name}}
        wanted = plistlib.dumps(spec)
        target = 'gui/' + str(os.getuid()) + '/' + label
        active = subprocess.run(['launchctl', 'print', target], capture_output=True).returncode == 0
        changed = not path.exists() or path.read_bytes() != wanted
        if changed or not active:
            if active:
                subprocess.run(['launchctl', 'bootout', target], check=True, capture_output=True, timeout=10)
            path.write_bytes(wanted)
            path.chmod(0o600)
            subprocess.run(['launchctl', 'bootstrap', 'gui/' + str(os.getuid()), str(path)],
                           check=True, capture_output=True, timeout=10)
    elif platform.system() == 'Linux':
        # User services require no privileged installer or unrestricted shell capability.
        def quoted(value):
            return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%') + '"'
        name = 'code-anywhere-node-agent.service'
        path = home / '.config/systemd/user' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        text = ('[Unit]\nDescription=Code Anywhere Node Agent\nAfter=network.target\n\n[Service]\nType=simple\n'
                'ExecStart=' + ' '.join(quoted(v) for v in command) + '\nEnvironment=' +
                quoted('PYTHONPATH=' + str(release)) + '\nRestart=on-failure\nRestartSec=3\nUMask=0077\n\n'
                '[Install]\nWantedBy=default.target\n')
        changed = not path.exists() or path.read_text() != text
        active = subprocess.run(['systemctl', '--user', 'is-active', '--quiet', name], capture_output=True).returncode == 0
        if changed:
            path.write_text(text)
            path.chmod(0o600)
            subprocess.run(['systemd-analyze', '--user', 'verify', str(path)], check=True, capture_output=True, timeout=10)
            subprocess.run(['systemctl', '--user', 'link', str(path)], check=True, capture_output=True, timeout=10)
            subprocess.run(['systemctl', '--user', 'daemon-reload'], check=True, capture_output=True, timeout=10)
        subprocess.run(['systemctl', '--user', 'enable', name], check=True, capture_output=True, timeout=10)
        if changed or not active:
            subprocess.run(['systemctl', '--user', 'restart', name], check=True, capture_output=True, timeout=15)
    else:
        raise Failure('platform')
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        try:
            reply = health()
            if reply.get('node_id') == node_id:
                return reply
        except (OSError, ValueError, Failure):
            pass
        time.sleep(.2)
    raise Failure('service')


def register(request):
    info = inspect(request)
    nid = request['node_id']
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{1,62}', nid):
        raise Failure('invalid')
    if (info['identity'] != request['identity'] or info['home'] != request['home']
            or info['workspace_root'] != request['workspace_root']
            or not re.fullmatch('[a-f0-9]{24}', request['revision'])):
        raise Failure('identity')
    doc = config()
    if doc.get('node_id', nid) != nid or doc.get('identity', info['identity']) != info['identity']:
        raise Failure('identity')
    idle()
    release = install_release(request)
    root = Path(info['workspace_root'])
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    doc.update(node_id=nid, name=request['name'], identity=info['identity'],
               workspace_root=str(root), registration_id=request['operation_id'])
    doc.setdefault('projects', {})
    write_json(config_path(), doc)
    ready = service(release, nid)
    return {**info, 'node_id': nid, 'release': str(release), 'python': sys.executable,
            'socket': str(Path.home() / '.local/run/code-anywhere/node.sock'), 'ready': ready}


def install_release(request):
    if not re.fullmatch('[a-f0-9]{24}', request['revision']):
        raise Failure('invalid')
    release = Path.home() / '.local/share/code-anywhere/node-agent/releases' / request['revision']
    for name, item in request['files'].items():
        path = Path(name)
        if path.is_absolute() or '..' in path.parts or not str(path).startswith('src/'):
            raise Failure('invalid')
        data = item['data'].encode()
        if hashlib.sha256(data).hexdigest() != item['sha256']:
            raise Failure('invalid')
        target = release / path
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if target.exists() and target.read_bytes() != data:
            raise Failure('identity')
        target.write_bytes(data)
        target.chmod(0o600)
    return release


def execution(request):
    """Owner-only administration, never available through the model's node MCP."""
    doc = config()
    if (identity() != request['identity'] or str(Path.home()) != request['home'] or
            doc.get('node_id') != request['node_id']):
        raise Failure('identity')
    mode = request['execution_mode']
    if mode not in {'project', 'trusted_full'} or not re.fullmatch('[a-f0-9]{32}', request['operation_id']):
        raise Failure('invalid')
    revision = doc.get('execution_revision', 0)
    repeated = doc.get('execution_operation') == request['operation_id'] and doc.get('execution_mode', 'project') == mode
    if not repeated and (revision != request['expected_revision'] or
                         doc.get('execution_mode', 'project') != request['expected_mode']):
        raise Failure('stale_execution')
    try:
        ready = health()
    except (Failure, OSError, ValueError):
        ready = {}
    upgraded = 'execution-mode-v1' not in ready.get('features', [])
    if upgraded:
        idle()
        release = install_release(request)
        ready = service(release, request['node_id'])
        if 'execution-mode-v1' not in ready.get('features', []):
            raise Failure('service')
    if not repeated:
        changed = doc.get('execution_mode', 'project') != mode
        doc.update(execution_mode=mode, execution_revision=revision + int(changed),
                   execution_operation=request['operation_id'])
        write_json(config_path(), doc)
    ready = health()
    if (ready.get('node_id') != request['node_id'] or ready.get('execution_mode') != mode or
            ready.get('execution_revision') != doc['execution_revision']):
        raise Failure('service')
    return {'node_id': request['node_id'], 'execution_mode': mode,
            'execution_revision': doc['execution_revision'], 'agent_upgraded': upgraded, 'ready': ready}


def configure(request):
    info = inspect(request)
    doc = config()
    if (info['identity'] != request['identity'] or info['home'] != request['home']
            or doc.get('node_id') != request['node_id'] or info['workspace_root'] != request['workspace_root']):
        raise Failure('identity')
    Path(info['workspace_root']).mkdir(parents=True, exist_ok=True, mode=0o700)
    doc.update(name=request['name'], workspace_root=info['workspace_root'])
    write_json(config_path(), doc)
    return info


def scaffold(name):
    return {'AGENTS.md': f'''# {name}

Project Context lives in recon/ on this computer.
- Read recon/PROGRESS.md before work and after context changes.
- Search recon/wiki/MEMORY.json for relevant active memories; candidates are unverified and current user instructions take precedence.
- Record completed answers, pending questions, decisions and the exact next action.
- Keep PROGRESS at most 250 lines. Move stable knowledge into recon/wiki/.
- Preserve user approval boundaries across sessions.
''', 'recon/PROGRESS.md': f'''# {name} — Project Context

## 📍 当前位置
项目目录和外脑已初始化，等待用户描述目标，尚未开始项目实现。

## 已完成
项目目录和外脑已创建。

## 待用户回复
项目目标和约束。

## 下一步
等待用户需求。
''', 'recon/decisions/archive.md': '# 已归档决策\n'}


def rename_new(source, target):
    libc = ctypes.CDLL(None, use_errno=True)
    if platform.system() == 'Linux':
        result = libc.renameat2(-100, os.fsencode(source), -100, os.fsencode(target), 1)
    elif platform.system() == 'Darwin':
        result = libc.renamex_np(os.fsencode(source), os.fsencode(target), 4)
    else:
        raise Failure('platform')
    if result:
        code = ctypes.get_errno()
        if code in {errno.EEXIST, errno.ENOTEMPTY}:
            raise Failure('exists')
        raise OSError(code, os.strerror(code))


def create_project(request):
    doc = config()
    if request['identity'] != identity() or request['node_id'] != doc.get('node_id'):
        raise Failure('identity')
    root = workspace(request['workspace_root'])
    if str(root) != doc.get('workspace_root') or not root.is_dir():
        raise Failure('scope')
    name, operation = request['name'], request['operation_id']
    if (not isinstance(name, str) or not 1 <= len(name) <= 80 or not name[0].isalnum()
            or not all(c.isalnum() or c in ' -_.' for c in name) or not re.fullmatch('[a-f0-9]{32}', operation)):
        raise Failure('invalid')
    target, temporary = root / name, root / ('.ca-new-' + operation)
    project_id, value = request['project_id'], request['grant']
    allowed = {'node.info', 'fs.read', 'fs.write', 'shell.run'}
    if (not re.fullmatch(r'[A-Za-z0-9_-]{2,80}', project_id) or value.get('roots') != [str(target)]
            or not set(value.get('capabilities', [])) <= allowed or not isinstance(value.get('secret'), str)
            or len(value['secret']) < 32 or value.get('enabled') is not True):
        raise Failure('scope')
    old = doc.setdefault('projects', {}).get(project_id)
    if old and old != value:
        raise Failure('identity')
    marker = '.code-anywhere-project'
    if target.exists() or target.is_symlink():
        if target.is_symlink() or not (target / marker).is_file() or (target / marker).read_text() != operation:
            raise Failure('exists')
    else:
        if temporary.is_symlink():
            raise Failure('scope')
        temporary.mkdir(mode=0o700, exist_ok=True)
        for path, text in scaffold(name).items():
            out = temporary / path
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text)
        (temporary / 'recon/wiki').mkdir(exist_ok=True)
        (temporary / marker).write_text(operation)
        rename_new(temporary, target)
    doc['projects'][project_id] = value
    write_json(config_path(), doc)
    return {'directory': str(target), 'project_id': project_id, 'node_id': doc['node_id'],
            'brain': str(target / 'recon/PROGRESS.md')}


def handle(request):
    action = request.get('action')
    if action == 'inspect':
        return inspect(request)
    if action == 'health':
        info = inspect(request)
        if request.get('identity') and info['identity'] != request['identity']:
            raise Failure('identity')
        try:
            ready = health()
            if ready.get('node_id') != request.get('node_id'):
                raise Failure('identity')
            return {**info, 'ready': ready}
        except (OSError, ValueError):
            raise Failure('service')
    if action not in {'register', 'create_project', 'configure', 'execution'}:
        raise Failure('invalid')
    lock = Path.home() / '.local/state/code-anywhere/node-provision.lock'
    lock.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as output:
        try:
            fcntl.flock(output, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Failure('busy')
        return {'register': register, 'create_project': create_project, 'configure': configure,
                'execution': execution}[action](request)


def main():
    try:
        if sys.version_info < (3, 10):
            raise Failure('python')
        request = json.load(sys.stdin)
        result = {'ok': True, 'data': handle(request)}
    except Failure as exc:
        result = {'ok': False, 'code': exc.code}
    except FileExistsError:
        result = {'ok': False, 'code': 'exists'}
    except PermissionError:
        result = {'ok': False, 'code': 'permissions'}
    except Exception:
        result = {'ok': False, 'code': 'invalid'}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
