"""Discover project/node grants and attach multiple named nodes to one project."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re

from .policy import grant, load_config


def config_path(directory, project, node):
    directory = Path(directory)
    legacy = directory / (project + ".json")
    if legacy.exists() and load_config(legacy).get("node_id") == node:
        return legacy
    return directory / (project + "--" + node + ".json")


def inventory(directory, project=None):
    rows = []
    for path in sorted(Path(directory).glob("*.json")):
        doc = load_config(path)
        if not all(key in doc for key in ["node_id", "project_id", "ssh_command"]):
            continue
        if project and doc["project_id"] != project:
            continue
        value = doc.get("projects", {}).get(doc["project_id"], {})
        rows.append({"node_id": doc["node_id"], "project_id": doc["project_id"],
                     "enabled": value.get("enabled", False), "roots": value.get("roots", []),
                     "proxy_config": str(path)})
    return rows


def attach(directory, config):
    directory, config = Path(directory), Path(config).resolve()
    doc = load_config(config)
    value = grant(doc, doc["project_id"])
    path = directory / "opencode.json"
    data = json.loads(path.read_text()) if path.exists() else {}
    servers = data.setdefault("mcp", {}).setdefault("servers", {})
    alias = "node_" + re.sub(r"[^A-Za-z0-9_]", "_", doc["node_id"])
    for name, settings in servers.items():
        command = settings.get("command", [])
        if "--config" in command and command[command.index("--config") + 1:] == [str(config)]:
            alias = name
            break
    if alias in servers and str(config) not in servers[alias].get("command", []):
        raise ValueError("MCP node name is already used by another configuration")
    servers[alias] = {"type": "local", "command": ["/usr/bin/python3", "-m", "src.node_agent", "mcp", "--config", str(config)],
                      "environment": {"PYTHONPATH": doc["local_release"]}, "codemode": False,
                      "timeout": {"startup": 15000, "execution": 30000}}
    permissions = data.setdefault("permissions", [])
    rule = {"action": alias + "_*", "resource": "*", "effect": "allow"}
    if rule not in permissions:
        permissions.append(rule)
    directory.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n")
    temporary.chmod(0o600)
    temporary.replace(path)
    return {"node_id": doc["node_id"], "project_id": doc["project_id"],
            "mcp_name": alias, "roots": value["roots"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path, default=Path.home() / ".config/code-anywhere/nodes")
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list")
    listing.add_argument("--project")
    linking = commands.add_parser("attach")
    linking.add_argument("--directory", type=Path, required=True)
    linking.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    result = inventory(args.registry, args.project) if args.command == "list" else attach(args.directory, args.config)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
