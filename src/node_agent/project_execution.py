"""Command access for explicitly authorized Runtime projects and topics."""

import argparse
import asyncio
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re

from src.config import PROCESS_STATE_DIR

from .account import AccountNodes
from .policy import grant as node_grant, load_config, require
from .project_access import ProjectNodeGrant, caller_grant, workspace_grant
from .registry import IDENTIFIER, private_json

GRANTS_FILE = Path.home() / ".config/code-anywhere/node-execution.json"
JOBS_DIR = PROCESS_STATE_DIR / "project-node-jobs"
JOB_ID = re.compile(r"[0-9a-f]{32}")


@dataclass(frozen=True)
class ExecutionGrant(ProjectNodeGrant):
    project_id: str


def _grant_for(workspace):
    binding, entry = workspace_grant(GRANTS_FILE, workspace, "node execution")
    project_id = entry.get("project_id")
    if not isinstance(project_id, str) or not IDENTIFIER.fullmatch(project_id):
        raise ValueError("Invalid node execution project_id")
    return ExecutionGrant(binding.workspace, binding.topic_id, binding.node_id, project_id)


def _job_record(job_id):
    if not JOB_ID.fullmatch(job_id):
        raise ValueError("Invalid node job ID")
    return JOBS_DIR / (job_id + ".json")


async def _access():
    grant, session = await caller_grant(_grant_for)
    nodes = AccountNodes()
    _, configuration = nodes.configuration(grant.node_id, project_id=grant.project_id)
    require(node_grant(configuration, grant.project_id), "shell.run")
    return grant, session, nodes


async def start(command, cwd, timeout):
    grant, _, nodes = await _access()
    JOBS_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    job = await nodes.call(grant.node_id, "shell.start",
                           {"command": command, "cwd": cwd, "timeout": timeout}, project_id=grant.project_id)
    job_id = job["job_id"]
    try:
        private_json(_job_record(job_id), asdict(grant))
    except (OSError, ValueError) as error:
        raise RuntimeError(f"Node accepted job {job_id}, but its project receipt could not be saved. "
                           "Do not resubmit the command. Give this job ID to the Code Anywhere operator.") from error
    return {"node_id": grant.node_id, **job}


async def status(job_id, cursor):
    grant, session, nodes = await _access()
    try:
        owner = load_config(_job_record(job_id))
    except FileNotFoundError:
        raise PermissionError("No job receipt for this project and topic") from None
    if owner != asdict(grant):
        raise PermissionError("This job does not belong to this project and topic")
    result = await nodes.call(grant.node_id, "job.status", {"job_id": job_id, "cursor": cursor},
                              project_id=grant.project_id)
    if await caller_grant(_grant_for) != (grant, session):
        raise PermissionError("The calling session or node execution grant changed during the read")
    return {"node_id": grant.node_id, **result}


def main():
    parser = argparse.ArgumentParser(description=__doc__, prog="ca")
    commands = parser.add_subparsers(dest="action", required=True)
    shell = commands.add_parser("node-shell", help="Start a command on the current project's authorized node")
    shell.add_argument("--cwd", required=True, help="Absolute working directory on the node")
    shell.add_argument("--timeout", type=int, default=300, help="Command timeout in seconds (1–3600)")
    shell.add_argument("command", help="Remote shell command as one argument")
    job = commands.add_parser("node-job", help="Read status and output using the returned job ID")
    job.add_argument("job_id")
    job.add_argument("--cursor", type=int, default=0)
    args = parser.parse_args()
    if args.action == "node-shell":
        request = start(args.command, args.cwd, args.timeout)
    else:
        request = status(args.job_id, args.cursor)
    try:
        result = asyncio.run(request)
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
