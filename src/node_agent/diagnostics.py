"""Resolve owner-configured diagnostic access against the live Runtime binding."""

import asyncio
from dataclasses import dataclass
from datetime import timedelta
import json
from pathlib import Path, PurePosixPath
import shlex

from src import backends, config, procinfo
from src.session_mcp import _http, caller_processes

from . import diagnostic_filter
from .account import AccountNodes
from .policy import load_config
from .registry import IDENTIFIER

GRANTS_FILE = Path.home() / ".config/code-anywhere/node-diagnostics.json"


@dataclass(frozen=True)
class DiagnosticGrant:
    workspace: str
    topic_id: int
    node_id: str
    directory: str


def _grant_for(workspace):
    try:
        document = load_config(GRANTS_FILE)
    except FileNotFoundError:
        raise PermissionError("No node diagnostics grant for this workspace") from None
    if not isinstance(document, dict) or document.get("version") != 1 or not isinstance(document.get("grants"), list):
        raise ValueError("Invalid node diagnostics grants")
    grants = [item for item in document["grants"] if isinstance(item, dict)
              and item.get("workspace") == workspace]
    if len(grants) != 1:
        raise PermissionError("No unique node diagnostics grant for this workspace")
    grant = grants[0]
    topic_id, node_id, directory = (grant.get(key) for key in ("topic_id", "node_id", "directory"))
    if (grant.get("profile") != "seatalk-desktop" or type(topic_id) is not int or topic_id <= 0
            or not isinstance(node_id, str) or not IDENTIFIER.fullmatch(node_id)
            or not isinstance(directory, str) or not PurePosixPath(directory).is_absolute()):
        raise ValueError("Invalid node diagnostics grant")
    return DiagnosticGrant(workspace, topic_id, node_id, directory)


async def _caller_grant():
    ancestors = caller_processes()
    if not ancestors:
        raise PermissionError("Run node diagnostics from an authorized Code Anywhere Codex session")
    pid, start = ancestors[0]
    workspace = procinfo.cwd(pid)
    if not workspace:
        raise PermissionError("Cannot verify the calling Codex workspace")
    grant = _grant_for(str(Path(workspace).resolve()))
    active = await _http("GET", f"http://127.0.0.1:{config.RUNTIME_BOT_PORT}/sessions/active", timeout=5)
    for session in active["sessions"]:
        if (session.get("backend") != "codex" or session.get("topic_id") != grant.topic_id
                or not session.get("cwd") or str(Path(session["cwd"]).resolve()) != grant.workspace):
            continue
        pane = session["tmux_pane"]
        if (await backends.pane_processes(pane, "codex") != [pid] or procinfo.start_token(pid) != start):
            continue
        native = await backends.codex_transcript(pane, grant.workspace)
        if native and native[0] == session["session_id"]:
            return grant, native[0]
    raise PermissionError("This process is not the current Codex session for the authorized Telegram topic")


def _time_options(start, end):
    if not start and not end:
        return []
    try:
        first, last = map(diagnostic_filter.parse_time, (start, end))
        if first.utcoffset() is not None and last.utcoffset() is not None and timedelta(0) < last - first <= timedelta(hours=2):
            return ["--start", first.isoformat(), "--end", last.isoformat()]
    except ValueError:
        pass
    raise ValueError("Use two ISO timestamps with timezone offsets and a window of at most two hours")


async def _read_node(grant, options):
    node = AccountNodes()
    source = Path(diagnostic_filter.__file__).read_text()
    command = shlex.join(["/usr/bin/env", "python3", "-c", source, grant.directory, *options])
    job = await node.call(grant.node_id, "shell.start", {"command": command, "cwd": grant.directory, "timeout": 15})
    job_id, cursor, output = job["job_id"], 0, []
    for _ in range(22):
        status = await node.call(grant.node_id, "job.status", {"job_id": job_id, "cursor": cursor})
        cursor, chunks = status["next_cursor"], status["chunks"]
        if status.get("truncated"):
            raise RuntimeError("Node diagnostic output was truncated")
        output.extend(chunk["text"] for chunk in chunks if chunk["stream"] == "stdout")
        if status["status"] == "completed" and status["exit_code"] == 0:
            if len(chunks) < 24:
                return json.loads("".join(output))
        elif status["status"] != "running":
            raise RuntimeError(f"Node diagnostic read returned {status['status']} (exit {status.get('exit_code')})")
        await asyncio.sleep(0.35)
    raise TimeoutError(f"Node read job {job_id} is still unconfirmed")


async def read_project_logs(start="", end=""):
    options = _time_options(start, end)
    grant, session = await _caller_grant()
    result = await _read_node(grant, options)
    if await _caller_grant() != (grant, session):
        raise PermissionError("The calling session or node diagnostics grant changed during the read")
    return {"node_id": grant.node_id, **result}
