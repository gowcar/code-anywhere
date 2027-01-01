#!/usr/bin/env python3
"""Generate launchd services for an existing native V2 installation on macOS."""
import argparse
import os
import plistlib
import re
import tempfile
from pathlib import Path

ROLES = {"gateway": "telegram_gateway", "guardian": "guardian", "runtime": "runtime"}


def services(repo, home, python, *, instance, account, path, opencode=None):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", instance):
        raise ValueError("Invalid instance label")
    for role, module in ROLES.items():
        label = f"com.code-anywhere.{instance}.{role}"
        env = {
            "HOME": str(home), "PATH": path, "PYTHONUNBUFFERED": "1",
            "LANG": "en_US.UTF-8", "SHELL": "/bin/zsh", "CODE_ANYWHERE_ROLE": role,
            "CODE_ANYWHERE_CONFIG": str(home / ".config/code-anywhere/config.env"),
        }
        if role != "gateway":
            env["CODE_ANYWHERE_NO_BOT_TOKEN"] = "1"
        if role == "runtime" and opencode:
            env.update({"CODE_ANYWHERE_OPENCODE_" + k: v for k, v in opencode.items()})
        logfile = str(repo / "logs" / (role + ".log"))
        job = {
            "Label": label, "ProgramArguments": [str(python), "-m", f"src.{module}.main"],
            "WorkingDirectory": str(repo), "EnvironmentVariables": env,
            "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 10,
            "Umask": 0o077, "StandardOutPath": logfile, "StandardErrorPath": logfile,
            "AbandonProcessGroup": True,
        }
        if account:
            job["UserName"] = account
            env.update(USER=account, LOGNAME=account)
        yield job


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=Path.home())
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--python", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--instance", default="default")
    parser.add_argument("--account", help="Specify only for system LaunchDaemons")
    parser.add_argument("--opencode", action="store_true", help="Use existing projects.json")
    parser.add_argument("--path", default=os.environ.get("PATH", os.defpath))
    args = parser.parse_args()
    home, repo = args.home.resolve(), args.repo.resolve()
    python = args.python or repo / ".venv/bin/python"
    if not python.is_absolute() or not python.is_file():
        parser.error("Provide the absolute path to the installed Python interpreter")
    oc = None
    if args.opencode:
        import json
        settings = json.loads((home / ".config/code-anywhere/projects.json").read_text())
        oc = {key.upper(): settings[key] for key in ("url", "public_url", "password_file", "threads_config")}
        oc["STATE"] = settings["bridge_state"]
    (repo / "logs").mkdir(exist_ok=True)
    args.out.mkdir(parents=True, exist_ok=True)
    for job in services(repo, home, python, instance=args.instance, account=args.account,
                        path=args.path, opencode=oc):
        target = args.out / (job["Label"] + ".plist")
        with tempfile.NamedTemporaryFile(dir=args.out, delete=False) as stream:
            plistlib.dump(job, stream)
        Path(stream.name).replace(target)
        print(target)


if __name__ == "__main__":
    main()
