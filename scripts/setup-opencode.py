#!/usr/bin/env python3
"""Install the pinned single-user OpenCode runtime without touching Guardian.

Keys come from an existing environment variable. Existing credentials and
provider configuration are preserved on subsequent runs.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import ipaddress
import json
import os
from pathlib import Path
import platform
import secrets
import subprocess
import sys
import tarfile
import tempfile
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.design_systems import install_opencode as install_design_systems

VERSION = "2.5.1"
RELEASES = {
    "x64": "44fb9fb3de611c98ea42a1f5b5fc016952044f69afafd392b86f867b64291def",
    "arm64": "6afc1b953127381518082622e338aec53d4f11f4840d99c3123e3b8845f23372",
}
ARCHITECTURES = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}


def configure(root: Path, workspace: Path, binary: Path, port: int, key: str, base_url: str, model: str,
              hostname: str = "127.0.0.1") -> str:
    ipaddress.ip_address(hostname)
    if "%" in hostname:
        raise ValueError("Use an unscoped literal bind IP address")
    for path in [root, workspace, binary]:
        if any(c.isspace() or c in {'"', "%"} for c in str(path)):
            raise ValueError("Deployment paths must not contain whitespace, quotes, or percent signs")
    root.mkdir(parents=True, exist_ok=True)
    root.chmod(0o700)
    workspace.mkdir(parents=True, exist_ok=True)
    for name in ["config/opencode", "data", "cache", "state"]:
        (root / name).mkdir(parents=True, exist_ok=True)
    env_file = root / "server.env"
    if not env_file.exists():
        if not key or any(c in key for c in ["\n", "\r", '"', "\\"]):
            raise ValueError("A nonempty single-line API key is required for initial setup")
        env_file.write_text("OPENCODE_SERVER_PASSWORD=" + secrets.token_urlsafe(40) + '\nCA_MODEL_API_KEY="' + key + '"\n')
        env_file.chmod(0o600)
    environment = dict(line.split("=", 1) for line in env_file.read_text().splitlines() if line)
    password_file = root / "password"
    password_file.write_text(environment["OPENCODE_SERVER_PASSWORD"].strip('"') + "\n")
    password_file.chmod(0o600)
    config = root / "config/opencode/opencode.json"
    if not config.exists():
        discovery = Path(__file__).resolve().with_name("node-discovery")
        config.write_text(json.dumps({
            "$schema": "https://opencode.ai/config.json", "model": "yard/" + model, "autoupdate": False,
            "providers": {"yard": {
                "name": "Work models", "env": ["CA_MODEL_API_KEY"],
                "package": "@opencode/ai/providers/openai-compatible/responses",
                "settings": {"baseURL": base_url, "apiKey": "{env:CA_MODEL_API_KEY}", "transport": "http"},
                "models": {model: {"name": model}},
            }},
            "mcp": {"servers": {
                "ca_nodes": {"type": "local", "command": [str(discovery)], "codemode": False},
            }},
        }, indent=2) + "\n")
        install_design_systems(config)
    tool_path = os.environ.get("PATH", os.defpath)
    if "\n" in tool_path or "\r" in tool_path:
        raise ValueError("Invalid tool PATH")
    tool_path = tool_path.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return f'''[Unit]
Description=Code Anywhere OpenCode work runtime
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory={workspace}
Environment="PATH={tool_path}"
Environment="XDG_CONFIG_HOME={root}/config"
Environment="XDG_DATA_HOME={root}/data"
Environment="XDG_STATE_HOME={root}/state"
Environment="XDG_CACHE_HOME={root}/cache"
Environment=OPENCODE_DISABLE_CLAUDE_CODE=1
Environment=OPENCODE_DISABLE_CLAUDE_CODE_SKILLS=1
EnvironmentFile={root}/server.env
ExecStart="{binary}" serve --hostname {hostname} --port {port}
Restart=on-failure
RestartSec=3
KillMode=control-group
TimeoutStopSec=30
UMask=0077

[Install]
WantedBy=default.target
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.home() / ".local/share/code-anywhere/opencode/work")
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--port", type=int, default=4096)
    parser.add_argument("--hostname", default="127.0.0.1", help="Literal IP address to bind")
    parser.add_argument("--base-url", required=True, help="OpenAI Responses-compatible provider endpoint")
    parser.add_argument("--model", default="gpt-6.1-sol")
    parser.add_argument("--api-key-env", default="ANTHROPIC_API_KEY")
    parser.add_argument("--binary", type=Path, help="Use an existing verified OpenCode v2 executable")
    parser.add_argument("--start", action="store_true", help="Enable/start the independent systemd user service")
    args = parser.parse_args()
    arch = ARCHITECTURES.get(platform.machine().lower())
    if platform.system() != "Linux" or arch is None:
        parser.error("This systemd installer supports Linux x86_64 and arm64")
    if not 1024 <= args.port <= 65535:
        parser.error("Choose an unprivileged port between 1024 and 65535")
    install = Path.home() / ".local/share/code-anywhere/opencode" / VERSION
    binary = args.binary.expanduser().resolve() if args.binary else install / "opencode"
    if args.binary and (not binary.is_file() or not os.access(binary, os.X_OK)):
        parser.error("--binary must point to a regular executable file")
    if not binary.exists():
        url = f"https://github.com/anomalyco/opencode/releases/download/v{VERSION}/opencode-linux-{arch}.tar.gz"
        with urllib.request.urlopen(url, timeout=90) as response:
            package = response.read()
        if hashlib.sha256(package).hexdigest() != RELEASES[arch]:
            raise RuntimeError("OpenCode release checksum mismatch")
        install.mkdir(parents=True, exist_ok=True)
        with tarfile.open(fileobj=io.BytesIO(package)) as archive:
            member = archive.getmember("opencode")
            if not member.isfile():
                raise RuntimeError("Release does not contain a regular OpenCode binary")
            with archive.extractfile(member) as source:
                binary.write_bytes(source.read())
        binary.chmod(0o755)
    unit = configure(args.root.resolve(), args.workspace.resolve(), binary, args.port,
                     os.getenv(args.api_key_env, ""), args.base_url, args.model, args.hostname)
    path = Path.home() / ".config/systemd/user/code-anywhere-opencode-work.service"
    path.parent.mkdir(parents=True, exist_ok=True)
    # Validate before replacing an installed service so a bad candidate cannot
    # leave the runtime unstartable.
    with tempfile.TemporaryDirectory(prefix="ca-opencode-unit-") as temporary:
        candidate = Path(temporary) / path.name
        candidate.write_text(unit)
        subprocess.run(["systemd-analyze", "--user", "verify", str(candidate)], check=True)
    path.write_text(unit)
    link = Path.home() / ".local/bin/opencode"
    link.parent.mkdir(parents=True, exist_ok=True)
    if not link.exists() and not link.is_symlink():
        link.symlink_to(binary)
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    if args.start:
        subprocess.run(["systemctl", "--user", "enable", path.name], check=True)
        subprocess.run(["systemctl", "--user", "restart", path.name], check=True)
    print(f"OpenCode {VERSION}: {path.name}; HTTP bind {args.hostname}:{args.port}; protected state {args.root}")


if __name__ == "__main__":
    main()
