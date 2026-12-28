"""Match the real caller to an owner-authorized Runtime project and Topic."""

from dataclasses import dataclass
from pathlib import Path

import aiohttp

from src import backends, config, procinfo
from src.session_mcp import _http, caller_processes

from .policy import load_config
from .registry import IDENTIFIER


@dataclass(frozen=True)
class ProjectNodeGrant:
    workspace: str
    topic_id: int
    node_id: str


def workspace_grant(path, workspace, purpose):
    try:
        document = load_config(path)
    except FileNotFoundError:
        raise PermissionError(f"No {purpose} grant for this workspace") from None
    if not isinstance(document, dict) or document.get("version") != 1 or not isinstance(document.get("grants"), list):
        raise ValueError(f"Invalid {purpose} grants")
    matches = [item for item in document["grants"] if isinstance(item, dict) and item.get("workspace") == workspace]
    if len(matches) != 1:
        raise PermissionError(f"No unique {purpose} grant for this workspace")
    grant = matches[0]
    topic_id, node_id = grant.get("topic_id"), grant.get("node_id")
    if type(topic_id) is not int or topic_id <= 0 or not isinstance(node_id, str) or not IDENTIFIER.fullmatch(node_id):
        raise ValueError(f"Invalid {purpose} grant")
    return ProjectNodeGrant(workspace, topic_id, node_id), grant


async def caller_grant(load_grant):
    ancestors = caller_processes()
    if not ancestors:
        raise PermissionError("Run this command from an authorized Code Anywhere Codex session")
    pid, start = ancestors[0]
    workspace = procinfo.cwd(pid)
    if not workspace:
        raise PermissionError("Cannot verify the calling Codex workspace")
    grant = load_grant(str(Path(workspace).resolve()))
    try:
        active = await _http("GET", f"http://127.0.0.1:{config.RUNTIME_BOT_PORT}/sessions/active", timeout=5)
    except (aiohttp.ClientError, TimeoutError) as error:
        raise RuntimeError("Code Anywhere Runtime could not verify the current topic binding") from error
    for session in active["sessions"]:
        if (session.get("backend") != "codex" or session.get("topic_id") != grant.topic_id
                or not session.get("cwd") or str(Path(session["cwd"]).resolve()) != grant.workspace):
            continue
        pane = session["tmux_pane"]
        if await backends.pane_processes(pane, "codex") != [pid] or procinfo.start_token(pid) != start:
            continue
        native = await backends.codex_transcript(pane, grant.workspace)
        if native and native[0] == session["session_id"]:
            return grant, native[0]
    raise PermissionError("This process is not the current Codex session for the authorized Telegram topic")
