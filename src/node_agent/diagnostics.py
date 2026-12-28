"""Resolve owner-configured diagnostic access against the live Runtime binding."""

import asyncio
from dataclasses import dataclass
from datetime import timedelta
import json
from pathlib import Path, PurePosixPath
import shlex

from . import diagnostic_filter
from .account import AccountNodes
from .project_access import ProjectNodeGrant, caller_grant, workspace_grant

GRANTS_FILE = Path.home() / ".config/code-anywhere/node-diagnostics.json"


@dataclass(frozen=True)
class DiagnosticGrant(ProjectNodeGrant):
    directory: str


def _grant_for(workspace):
    binding, grant = workspace_grant(GRANTS_FILE, workspace, "node diagnostics")
    directory = grant.get("directory")
    if (grant.get("profile") != "seatalk-desktop"
            or not isinstance(directory, str) or not PurePosixPath(directory).is_absolute()):
        raise ValueError("Invalid node diagnostics grant")
    return DiagnosticGrant(binding.workspace, binding.topic_id, binding.node_id, directory)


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
    grant, session = await caller_grant(_grant_for)
    result = await _read_node(grant, options)
    if await caller_grant(_grant_for) != (grant, session):
        raise PermissionError("The calling session or node diagnostics grant changed during the read")
    return {"node_id": grant.node_id, **result}
