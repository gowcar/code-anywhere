"""Local Unix-socket node daemon. Jobs outlive a disconnected MCP/SSH client."""
from __future__ import annotations

import asyncio
import base64
import codecs
import contextlib
import fcntl
import json
import os
from pathlib import Path
import platform
import signal
import sqlite3
import stat
import tempfile
import time
import uuid

from .policy import (MAX_FILE, MAX_FRAME, grant, load_config, require, restricted_parent,
                     sandbox_profile, scoped_path, verify, execution_grant, execution_mode)

MAX_OUTPUT = 2 * 1024 * 1024


async def inspect_life(project, request_id, params):
    """Opt-in, fixed local reader. No caller-supplied program, path, URL or shell."""
    payload = json.dumps(dict(project=project, id=request_id, params=params)).encode()
    if len(payload) > 4096:
        raise ValueError("Life query too large")
    proc = await asyncio.create_subprocess_exec(
        "/usr/bin/sudo", "-n", "/opt/mini-agents/life-inspect",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        raw, _ = await asyncio.wait_for(proc.communicate(payload), 15)
    finally:
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
    if proc.returncode:
        raise RuntimeError("Life inspection unavailable or query refused")
    data = json.loads(raw)
    if not isinstance(data, dict) or len(json.dumps(data)) > MAX_FRAME - 1024:
        raise ValueError("Invalid Life response")
    return data


class NodeDaemon:
    def __init__(self, config_path, state):
        self.config_path = Path(config_path)
        self.state = Path(state)
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.state.chmod(0o700)
        self.lock = (self.state / "daemon.lock").open("w")
        # Lock before opening/reconciling the database: a second daemon must not
        # mark the first daemon's live jobs as unknown.
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            self.lock.close()
            raise
        self.db = sqlite3.connect(self.state / "jobs.sqlite3")
        (self.state / "jobs.sqlite3").chmod(0o600)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS nonce(id TEXT PRIMARY KEY, created REAL);
            CREATE TABLE IF NOT EXISTS job(id TEXT PRIMARY KEY, project TEXT, cwd TEXT,
              status TEXT, created REAL, finished REAL, exit_code INTEGER, truncated INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS chunk(job TEXT, seq INTEGER PRIMARY KEY AUTOINCREMENT,
              stream TEXT, text TEXT);
        """)
        # A crash cannot prove whether a remote command finished. Never replay it.
        self.db.execute("UPDATE job SET status='unknown',finished=? WHERE status='running'", (time.time(),))
        self.db.commit()
        self.tasks = {}
        self.processes = {}
        self.server = None
        self.connection = {'state': 'starting'}

    async def request(self, message):
        config = load_config(self.config_path)
        if (set(message) == {'id', 'method', 'params'} and message.get('method') == 'node.health'
                and message.get('params') == {} and isinstance(message.get('id'), str)
                and len(message['id']) == 32):
            # Public identity only over an owner-only Unix socket. Provisioning
            # can verify a new service before any project grants exist.
            return {'node_id': config['node_id'], 'os': platform.system(),
                    'runtime_release': os.environ.get('CODE_ANYWHERE_NODE_RELEASE'),
                    'connection': dict(self.connection),
                    'features': ['project-memory-v1', 'execution-mode-v1'],
                    'execution_mode': execution_mode(config), 'execution_revision': config.get('execution_revision', 0),
                    'shell_sandbox': platform.system() == 'Darwin' and Path('/usr/bin/sandbox-exec').is_file()}
        value = verify(message, config)
        access = execution_grant(config, value)
        try:
            self.db.execute("INSERT INTO nonce VALUES(?,?)", (message["id"], time.time()))
            self.db.execute("DELETE FROM nonce WHERE created<?", (time.time() - 900,))
            self.db.commit()
        except sqlite3.IntegrityError:
            raise PermissionError("Node request was already used") from None
        method, params, project = message["method"], message["params"], message["project_id"]
        if method == "life.inspect":
            require(value, method)
            result = await inspect_life(project, message["id"], params)
            # Do not release private results after an in-flight revocation or key rotation.
            current = verify(message, load_config(self.config_path))
            require(current, method)
            return result
        if method == "node.info":
            require(value, method)
            return {"node_id": load_config(self.config_path)["node_id"], "os": platform.system(),
                    'runtime_release': os.environ.get('CODE_ANYWHERE_NODE_RELEASE'),
                    'connection': dict(self.connection),
                    "project_id": project, "roots": value["roots"], "capabilities": value["capabilities"],
                    "features": ["project-memory-v1", "execution-mode-v1"],
                    "execution_mode": access['execution_mode'], "execution_revision": access['execution_revision'],
                    "shell_sandbox": platform.system() == "Darwin" and Path("/usr/bin/sandbox-exec").exists()}
        if method in {'memory.read', 'memory.write'}:
            require(value, 'fs.write' if method == 'memory.write' else 'fs.read')
            action = params['action']
            allowed = {'add', 'revise'} if method == 'memory.write' else {'search', 'get', 'document', 'summary'}
            if action not in allowed:
                raise PermissionError('Memory operation is not granted')
            parent, _ = restricted_parent(value, params['root'].rstrip('/') + '/recon/wiki/MEMORY.json')
            try:
                from src.project_memory import MemoryStore
                return getattr(MemoryStore(params['root'], parent_fd=parent), action)(**params.get('arguments', {}))
            finally:
                os.close(parent)
        if method == "fs.read":
            require(value, method)
            parent, name = restricted_parent(access, params["path"])
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
                with os.fdopen(fd, "rb") as f:
                    st = os.fstat(f.fileno())
                    if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_FILE:
                        raise ValueError("Read requires a regular file no larger than 512 KiB")
                    content = f.read(MAX_FILE + 1)
                    if len(content) > MAX_FILE:
                        raise ValueError("File exceeded read limit")
                try:
                    return {"path": params["path"], "encoding": "utf8", "content": content.decode()}
                except UnicodeDecodeError:
                    return {"path": params["path"], "encoding": "base64", "content": base64.b64encode(content).decode()}
            finally:
                os.close(parent)
        if method == "fs.write":
            require(value, method)
            content = params["content"].encode()
            if len(content) > MAX_FILE:
                raise ValueError("Write exceeds 512 KiB")
            parent, name = restricted_parent(access, params["path"])
            tmp = ".ca-node-" + uuid.uuid4().hex
            try:
                mode = 0o600
                try:
                    st = os.stat(name, dir_fd=parent, follow_symlinks=False)
                    if not stat.S_ISREG(st.st_mode):
                        raise PermissionError("Write target must be a regular file")
                    mode = stat.S_IMODE(st.st_mode) & 0o777
                except FileNotFoundError:
                    pass
                fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, mode, dir_fd=parent)
                with os.fdopen(fd, "wb") as f:
                    f.write(content)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, name, src_dir_fd=parent, dst_dir_fd=parent)
                return {"path": params["path"], "bytes": len(content)}
            finally:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(tmp, dir_fd=parent)
                os.close(parent)
        if method in {"shell.start", "usb.inspect"}:
            require(value, "shell.run" if method == "shell.start" else method)
            cwd, _ = scoped_path(access, params.get("cwd", value["roots"][0]), real=True)
            if not cwd.is_dir():
                raise ValueError("Working directory does not exist")
            timeout = params.get("timeout", 300)
            if not isinstance(timeout, int) or not 1 <= timeout <= 3600:
                raise ValueError("Timeout must be between 1 and 3600 seconds")
            if method == "usb.inspect":
                command = "/usr/sbin/system_profiler SPUSBDataType -json"
            else:
                command = params["command"]
                if not isinstance(command, str) or not command.strip() or len(command) > 32768:
                    raise ValueError("A command of at most 32 KiB is required")
            if access['execution_mode'] != 'trusted_full' and (platform.system() != "Darwin" or not Path("/usr/bin/sandbox-exec").is_file()):
                raise PermissionError("Scoped shell requires the macOS sandbox; no unrestricted fallback")
            if len(self.tasks) >= 4:
                raise RuntimeError("Node already has four active jobs")
            job = uuid.uuid4().hex
            self.db.execute("INSERT INTO job(id,project,cwd,status,created) VALUES(?,?,?,'running',?)",
                            (job, project, str(cwd), time.time()))
            self.db.commit()
            capability = "shell.run" if method == "shell.start" else "usb.inspect"
            self.tasks[job] = asyncio.create_task(self.run_job(job, project, access, cwd, command, timeout, capability))
            self.tasks[job].add_done_callback(lambda _, key=job: self.tasks.pop(key, None))
            return {"job_id": job, "status": "running"}
        if method in {"job.status", "job.cancel"}:
            job = params["job_id"]
            self.owned_job(project, job)
            if method == "job.cancel":
                task = self.tasks.get(job)
                if task:
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task
                    self.db.execute("UPDATE job SET status='cancelled',finished=? WHERE id=? AND status='running'",
                                    (time.time(), job))
                    self.db.commit()
            return self.status(job, params.get("cursor", 0))
        raise ValueError("Unknown node method")

    def owned_job(self, project, job):
        row = self.db.execute("SELECT project FROM job WHERE id=?", (job,)).fetchone()
        if not row or row[0] != project:
            raise PermissionError("Job does not belong to this Project Grant")

    def status(self, job, cursor=0):
        if not isinstance(cursor, int) or cursor < 0:
            raise ValueError("Invalid output cursor")
        row = self.db.execute("SELECT status,exit_code,truncated FROM job WHERE id=?", (job,)).fetchone()
        chunks = [{"cursor": seq, "stream": stream, "text": text} for seq, stream, text in self.db.execute(
            "SELECT seq,stream,text FROM chunk WHERE job=? AND seq>? ORDER BY seq LIMIT 24", (job, cursor))]
        return {"job_id": job, "status": row[0], "exit_code": row[1], "truncated": bool(row[2]),
                "chunks": chunks, "next_cursor": chunks[-1]["cursor"] if chunks else cursor}

    async def run_job(self, job, project, value, cwd, command, timeout, capability):
        process = None
        status, code = "failed", None
        temporary = Path(tempfile.mkdtemp(prefix="ca-node-"))
        used = 0

        async def pump(reader, stream):
            nonlocal used
            decoder = codecs.getincrementaldecoder("utf8")("replace")
            while data := await reader.read(4096):
                text = decoder.decode(data)
                if used < MAX_OUTPUT:
                    text = text[:MAX_OUTPUT - used]
                    used += len(text)
                    self.db.execute("INSERT INTO chunk(job,stream,text) VALUES(?,?,?)", (job, stream, text))
                else:
                    self.db.execute("UPDATE job SET truncated=1 WHERE id=?", (job,))
                self.db.commit()

        async def monitor():
            while True:
                await asyncio.sleep(0.5)
                config = load_config(self.config_path)
                current = execution_grant(config, grant(config, project))
                if (value['execution_mode'] == 'trusted_full' and
                        (current['execution_mode'] != 'trusted_full' or
                         current['execution_revision'] != value['execution_revision'])):
                    raise PermissionError('Full execution permission was changed')
                require(current, capability)
                scoped_path(current, str(cwd), real=True)
                for original_root in value["roots"]:
                    # The process's installed sandbox cannot shrink in place.
                    # Stop it even if its cwd still falls inside a smaller grant.
                    scoped_path(current, str(Path(original_root).resolve()), real=True)

        watcher = asyncio.create_task(monitor())
        drains = []
        try:
            current_config = load_config(self.config_path)
            current = execution_grant(current_config, grant(current_config, project))
            require(current, capability)
            if value['execution_mode'] == 'trusted_full' and (
                    current['execution_mode'] != 'trusted_full' or
                    current['execution_revision'] != value['execution_revision']):
                raise PermissionError('Full permission changed before command start')
            full = value['execution_mode'] == 'trusted_full'
            environment = {**({k: v for k, v in os.environ.items() if k != 'PYTHONPATH'} if full else {}),
                           "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin" +
                                   ((':' + os.environ['PATH']) if full and os.environ.get('PATH') else ''),
                           "HOME": str(Path.home()), "TMPDIR": str(temporary), "LANG": "en_US.UTF-8"}
            argv = ["/bin/sh", "-c", command]
            if not full:
                profile = sandbox_profile([Path(x).resolve() for x in value["roots"]], temporary.resolve(), Path.home())
                argv = ["/usr/bin/sandbox-exec", "-p", profile, *argv]
            process = await asyncio.create_subprocess_exec(
                *argv,
                cwd=str(cwd), env=environment, stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True)
            self.processes[job] = process
            drains = [asyncio.create_task(pump(process.stdout, "stdout")),
                      asyncio.create_task(pump(process.stderr, "stderr"))]
            waiter = asyncio.create_task(process.wait())
            done, _ = await asyncio.wait([waiter, watcher], timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
            if watcher in done:
                watcher.result()
                raise PermissionError("Project Grant was revoked")
            if waiter not in done:
                status = "timeout"
            else:
                code = waiter.result()
                status = "completed" if code == 0 else "failed"
        except asyncio.CancelledError:
            status = "cancelled"
        except Exception:
            status = "failed"
            # Do not leak arbitrary exception/config values or commands to logs.
        finally:
            watcher.cancel()
            if process:
                # Kill the entire group, including background children holding output pipes open.
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                await process.wait()
            if drains:
                await asyncio.gather(*drains, return_exceptions=True)
            with contextlib.suppress(asyncio.CancelledError, PermissionError, ValueError, OSError):
                await watcher
            self.processes.pop(job, None)
            self.db.execute("UPDATE job SET status=?,exit_code=?,finished=? WHERE id=?",
                            (status, code, time.time(), job))
            self.db.commit()
            # Temporary output can be useful for a failed build; bounded job output is in SQLite.
            import shutil
            shutil.rmtree(temporary, ignore_errors=True)

    async def client(self, reader, writer):
        try:
            while line := await reader.readline():
                request_id = None
                try:
                    message = json.loads(line)
                    request_id = message.get("id")
                    result = {"id": request_id, "result": await self.request(message)}
                except Exception as exc:
                    # Error type is enough for the proxy; do not serialize request or credential values.
                    result = {"id": request_id, "error": type(exc).__name__}
                writer.write(json.dumps(result).encode() + b"\n")
                await writer.drain()
        except (ConnectionError, ValueError):
            pass
        finally:
            writer.close()
            await writer.wait_closed()

    async def serve(self, socket_path):
        path = Path(socket_path)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
        self.server = await asyncio.start_unix_server(self.client, path=str(path), limit=MAX_FRAME)
        path.chmod(0o600)
        outbound = None
        if load_config(self.config_path).get('outbound_urls'):
            from .link import run
            outbound = asyncio.create_task(run(self.config_path, str(path), status=self.connection,
                                              state_path=self.state / 'connection.json'))
        try:
            async with self.server:
                await self.server.serve_forever()
        finally:
            if outbound:
                outbound.cancel()
                await asyncio.gather(outbound, return_exceptions=True)
            for task in list(self.tasks.values()):
                task.cancel()
            await asyncio.gather(*list(self.tasks.values()), return_exceptions=True)
            self.db.close()
            with contextlib.suppress(FileNotFoundError):
                path.unlink()
            self.lock.close()
