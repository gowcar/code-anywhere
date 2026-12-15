#!/usr/bin/env python3
"""Migrate only Compass provider discovery and an explicitly supplied Codex login."""
import argparse
import base64
import datetime
import json
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
import subprocess
import urllib.request


def write_private(path, text):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(text)
    temp.chmod(0o600)
    temp.replace(path)


def codex_credential(document):
    tokens = document["tokens"]
    if not tokens.get("access_token") or not tokens.get("refresh_token"):
        raise ValueError("The supplied Codex login requires access and refresh tokens")
    part = tokens["access_token"].split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    account = tokens.get("account_id") or claims.get("https://api.openai.com/auth", {}).get("chatgpt_account_id")
    if not account or not isinstance(claims.get("exp"), (int, float)):
        raise ValueError("The supplied Codex login has no account/expiry metadata")
    return {"type": "oauth", "methodID": "chatgpt-browser", "access": tokens["access_token"],
            "refresh": tokens["refresh_token"], "expires": int(claims["exp"] * 1000),
            "metadata": {"accountID": account}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ssh-host", required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--server", required=True)
    parser.add_argument("--codex-auth", type=Path, required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{2,63}", args.ssh_host):
        parser.error("Use an existing simple SSH alias")
    root = args.root.resolve()
    value = codex_credential(json.loads(args.codex_auth.read_text()))
    password = (root / "password").read_text().strip()
    authorization = "Basic " + base64.b64encode(("opencode:" + password).encode()).decode()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def api(method, path, body=None):
        request = urllib.request.Request(args.server.rstrip("/") + path,
                                        data=None if body is None else json.dumps(body).encode(), method=method,
                                        headers={"Authorization": authorization, "Content-Type": "application/json"})
        with opener.open(request, timeout=20) as response:
            return json.load(response) if response.status != 204 else None

    existing = [x for x in api("GET", "/api/credential")["data"] if x["integrationID"] == "openai"]
    if existing and not any(x["value"].get("access") == value["access"] for x in existing):
        raise RuntimeError("An independent OpenAI login already exists; it was preserved")
    # Capture secrets directly into memory over SSH; neither stdout nor errors
    # printed by this installer contain the remote JSON or credential response.
    remote = """from pathlib import Path
import json
h=Path.home();d=json.loads((h/'.config/opencode/service.json').read_text())
env={k:d['env'][k] for k in ['COMPASS_DQP','COMPASS_SQP']}
plugin=(h/'workspace/opencode/plugins/compass-discovery/index.ts').read_text()
print(json.dumps({'environment':env,'plugin':plugin}))
"""
    result = subprocess.run(["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
                             args.ssh_host, shlex.join(["python3", "-c", remote])],
                            capture_output=True, text=True, timeout=20)
    if result.returncode:
        raise RuntimeError("Unable to read the selected Compass configuration")
    source = json.loads(result.stdout)
    for text in source["environment"].values():
        if not isinstance(text, str) or not text or any(x in text for x in ['\n', '\r', '"', '\\', '\0']):
            raise ValueError("Unsupported Compass environment credential format")
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = Path.home() / ".local/state/code-anywhere/backups/opencode" / (stamp + "-providers")
    backup.mkdir(mode=0o700, parents=True)
    for name in ["config/opencode/opencode.json", "server.env", "providers.env"]:
        p = root / name
        if p.exists():
            out = backup / name
            out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            shutil.copy2(p, out)
            out.chmod(0o600)
    database = root / "data/opencode/opencode.db"
    with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as source_db:
        with sqlite3.connect(backup / "opencode.db") as target_db:
            source_db.backup(target_db)
    (backup / "opencode.db").chmod(0o600)
    config_path = root / "config/opencode/opencode.json"
    document = json.loads(config_path.read_text())
    plugin_path = root / "config/opencode/plugins/compass-discovery/index.ts"
    write_private(plugin_path, source["plugin"])
    plugins = document.setdefault("plugins", [])
    if str(plugin_path.parent) not in plugins:
        plugins.append(str(plugin_path.parent))
    providers = document.setdefault("providers", {})
    providers.setdefault("openai", {"name": "Codex subscription", "settings": {"transport": "http"}})
    write_private(config_path, json.dumps(document, indent=2) + "\n")
    environment_file = root / "providers.env"
    preserved = [line for line in environment_file.read_text().splitlines()
                 if line.partition("=")[0] not in source["environment"]] if environment_file.exists() else []
    write_private(environment_file, "".join(line + "\n" for line in preserved) +
                  "".join(k + '=\"' + v + '\"\n' for k, v in source["environment"].items()))
    unit = Path.home() / ".config/systemd/user/code-anywhere-opencode-work.service.d/20-providers.conf"
    write_private(unit, "[Service]\nEnvironmentFile=" + str(root / "providers.env") + "\n")
    if not existing:
        api("POST", "/api/credential", {"integrationID": "openai", "label": "Codex subscription",
                                        "value": value, "activate": True})
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "--user", "restart", "code-anywhere-opencode-work"], check=True)
    print(json.dumps({"backup": str(backup), "compass_profiles": list(source["environment"]),
                      "codex_imported": not bool(existing), "yard_preserved": "yard" in providers}))


if __name__ == "__main__":
    main()
