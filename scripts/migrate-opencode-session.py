#!/usr/bin/env python3
"""Copy one native OpenCode transcript into a project backed by a scoped Node MCP."""
import argparse
import base64
import datetime
import json
from pathlib import Path
import re
import shlex
import subprocess
import urllib.error
import urllib.parse
import urllib.request


def private_file(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(value)
    path.chmod(0o600)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ssh-host", required=True)
    parser.add_argument("--session", required=True)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--node-config", type=Path, required=True)
    parser.add_argument("--server", required=True)
    parser.add_argument("--password-file", type=Path, required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]{2,80}", args.ssh_host) or not re.fullmatch(r"ses_[A-Za-z0-9_-]+", args.session):
        parser.error("Use a simple SSH alias and a native session ID")
    config = json.loads(args.node_config.read_text())
    project = config["projects"][config["project_id"]]
    directory = args.directory.resolve()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if any(directory.iterdir()):
        raise RuntimeError("Use an empty destination directory; existing project files were preserved")
    local_release = config["local_release"]
    mcp = {"type": "local", "command": ["/usr/bin/python3", "-m", "src.node_agent", "mcp", "--config", str(args.node_config)],
           "environment": {"PYTHONPATH": local_release}, "codemode": False,
           "timeout": {"startup": 15000, "execution": 30000}}
    permissions = [{"action": "*", "resource": "*", "effect": "ask"},
                   {"action": "node_*", "resource": "*", "effect": "allow"},
                   {"action": "shell", "resource": "*", "effect": "deny"}]
    private_file(directory / "opencode.json", json.dumps({"mcp": {"servers": {"node": mcp}},
                                                          "permissions": permissions}, indent=2) + "\n")
    private_file(directory / "AGENTS.md", f"""# misc — remote computer project

The source project lives on the user's computer, node `{config['node_id']}`.
Authorized computer directories: {', '.join(project['roots'])}.
This server directory holds connection/context files only.

Use the `node` MCP tools for all source files, searches, builds, device access and
commands. `node_shell` runs on the computer; set cwd to the original project
directory. Poll its job_id using node_job and its next_cursor; do not rerun a
command because it is still running. Use node_cancel to stop it. The source's
AGENTS/CLAUDE/recon instructions remain authoritative: read them on the computer
using node_read/node_shell before resuming work. Do not use the server's native
shell or assume /Users paths exist on the server.

The Project Grant persists across sessions. It independently restricts the proxy
and local Node daemon. If a required path is outside the grant, report the path;
do not work around the restriction or copy credentials into this directory.
Model inference and transcript storage run on myserver. The original computer
session remains intact and must not be run concurrently against the same files.
""")
    remote = """from pathlib import Path
import base64,json,sys,urllib.request
d=json.loads((Path.home()/'.local/state/opencode/service.json').read_text())
h={'Authorization':'Basic '+base64.b64encode(('opencode:'+d['password']).encode()).decode()}
o=urllib.request.build_opener(urllib.request.ProxyHandler({}))
r=o.open(urllib.request.Request(d['url']+'/api/experimental/session/""" + args.session + """/export',headers=h),timeout=90)
sys.stdout.write(r.read().decode())
"""
    exported = subprocess.run(["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", args.ssh_host,
                               shlex.join(["python3", "-c", remote])], capture_output=True, text=True, timeout=110)
    if exported.returncode:
        raise RuntimeError("Native session export failed; no transcript or secret was printed")
    source = json.loads(exported.stdout)
    transcript = source.get("data", source)
    if transcript["info"]["id"] != args.session or not isinstance(transcript["messages"], list):
        raise RuntimeError("Unexpected native export")
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = Path.home() / ".local/state/code-anywhere/migrations" / (stamp + "-" + args.session)
    backup.mkdir(mode=0o700, parents=True)
    private_file(backup / "session.json", json.dumps(transcript))
    password = args.password_file.read_text().strip()
    auth = "Basic " + base64.b64encode(("opencode:" + password).encode()).decode()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def api(method, path, body):
        request = urllib.request.Request(args.server.rstrip("/") + path, method=method,
                                        data=json.dumps(body).encode(),
                                        headers={"Authorization": auth, "Content-Type": "application/json"})
        with opener.open(request, timeout=120) as response:
            return json.load(response) if response.status != 204 else None

    imported = api("POST", "/api/experimental/session/import", {**transcript, "location": {"directory": str(directory)}})["data"]
    metadata = dict(imported.get("metadata") or {})
    metadata["code_anywhere_node"] = {"node": config["node_id"], "project": config["project_id"],
                                     "source_session": args.session,
                                     "source_directory": project["roots"][0]}
    api("PATCH", "/api/session/" + urllib.parse.quote(imported["id"], safe=""),
        {"metadata": metadata, "permissions": permissions})
    private_file(backup / "import-result.json", json.dumps({"session_id": imported["id"],
                                                           "directory": str(directory), "state": "imported"}))
    print(json.dumps({"session_id": imported["id"], "title": imported["title"], "directory": str(directory),
                      "exported_messages": len(transcript["messages"]), "backup": str(backup),
                      "node_id": config["node_id"], "project_id": config["project_id"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
