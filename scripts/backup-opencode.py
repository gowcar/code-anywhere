#!/usr/bin/env python3
"""Take online SQLite snapshots and a protected copy of configured workspaces.

Run when model/tool activity is idle for a consistent workspace copy. Secrets
are retained inside the 0700 backup, never printed or uploaded.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3


def snapshot(source: Path, target: Path):
    with sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True) as src:
        with sqlite3.connect(target) as dst:
            src.backup(dst)
            if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("SQLite backup integrity check failed")
    target.chmod(0o600)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-root", type=Path, default=Path.home() / ".local/share/code-anywhere/opencode/work")
    parser.add_argument("--control-db", type=Path, default=Path.home() / ".local/state/code-anywhere/opencode-work.sqlite3")
    parser.add_argument("--workspace", action="append", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=Path.home() / ".local/state/code-anywhere/backups/opencode")
    args = parser.parse_args()
    os.umask(0o077)
    destination = args.output_dir / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    destination.mkdir(parents=True, mode=0o700)
    manifest = {"created_at": datetime.now(timezone.utc).isoformat(), "workspaces": {}}
    try:
        # Include native blobs, credentials and other durable engine files. The
        # live SQLite/WAL are excluded; backup() snapshots the DB separately.
        shutil.copytree(args.runtime_root / "data/opencode", destination / "native-data", symlinks=True,
                        ignore=shutil.ignore_patterns("opencode.db", "opencode.db-wal", "opencode.db-shm", "log"))
        snapshot(args.runtime_root / "data/opencode/opencode.db", destination / "native.db")
        snapshot(args.control_db, destination / "control.sqlite3")
        shutil.copytree(args.runtime_root / "config", destination / "config", symlinks=True)
        for name in ["server.env", "password"]:
            shutil.copy2(args.runtime_root / name, destination / name)
            (destination / name).chmod(0o600)
        for index, workspace in enumerate(args.workspace):
            target = Path("workspaces") / f"{index}-{workspace.name}"
            shutil.copytree(workspace, destination / target, symlinks=True)
            manifest["workspaces"][str(workspace.resolve())] = str(target)
        manifest["complete"] = True
        (destination / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    except BaseException:
        (destination / "INCOMPLETE").touch()
        raise
    print(f"Protected OpenCode backup: {destination}")


if __name__ == "__main__":
    main()
