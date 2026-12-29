"""Keep the standalone Codex CLI and a custom model catalog current.

The bundled catalog is authoritative for *new* model metadata. Existing custom
entries are preserved. A new model is listed only after a real, ephemeral call
through the configured provider succeeds.
"""

import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import tomllib

from provision.setup import cli_env


HOME = Path.home()
STATE_DIR = HOME / ".local" / "share" / "code-anywhere" / "codex-freshness"
INTERVAL = 6 * 60 * 60


def catalog_models(raw: str) -> list[dict]:
    """Codex may print a status line before the JSON document."""
    data = json.loads(raw[raw.index("{"):])
    models = data["models"]
    if not isinstance(models, list) or any(not isinstance(m, dict) or not m.get("slug") for m in models):
        raise ValueError("invalid Codex model catalog")
    if len({m["slug"] for m in models}) != len(models):
        raise ValueError("duplicate model slugs")
    return models


def model_version(slug: str) -> tuple[int, int] | None:
    match = re.match(r"^gpt-(\d+)(?:\.(\d+))?(?:-|$)", slug)
    return (int(match[1]), int(match[2] or 0)) if match else None


def new_models(bundled: list[dict], existing: list[dict], baseline: list[dict] | None = None) -> list[dict]:
    present = {m["slug"] for m in existing}
    versions = [v for m in (baseline if baseline is not None else existing)
                if (v := model_version(m["slug"]))]
    newest = max(versions, default=(0, 0))
    return [m for m in bundled if m.get("visibility") == "list"
            and m["slug"] not in present and (v := model_version(m["slug"])) and v >= newest]


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def model_digest(model: dict) -> str:
    return digest(json.dumps(model, sort_keys=True, ensure_ascii=False).encode())


def atomic_json(path: Path, data: dict, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=".codex-freshness-",
                                     delete=False) as stream:
        temp = Path(stream.name)
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    try:
        temp.chmod(mode)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _toml_value(value: object) -> str:
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (str, int, float)):
        return json.dumps(value)
    raise ValueError("unsupported model provider setting")


def probe_model(codex: str, slug: str, overlay: dict, config: dict, env: dict[str, str]) -> bool:
    provider_name = config.get("model_provider")
    provider = config.get("model_providers", {}).get(provider_name, {})
    if not provider_name or not provider or provider.get("requires_openai_auth"):
        return False  # Never expose an unverified model if provider isolation is unavailable.
    if provider.get("env_key") and not env.get(provider["env_key"]):
        return False
    with tempfile.TemporaryDirectory(prefix="codex-freshness-probe-") as directory:
        root = Path(directory)
        catalog = root / "catalog.json"
        atomic_json(catalog, overlay)
        lines = [f"model_provider = {_toml_value(provider_name)}",
                 f"model_catalog_json = {_toml_value(str(catalog))}",
                 'model_reasoning_effort = "low"', f"[model_providers.{provider_name}]" ]
        lines += [f"{key} = {_toml_value(value)}" for key, value in provider.items()]
        (root / "config.toml").write_text("\n".join(lines) + "\n")
        probe_env = dict(env, CODEX_HOME=str(root))
        command = [codex, "exec", "--ephemeral", "--skip-git-repo-check", "--ignore-rules",
                   "-s", "read-only", "--effort", "low", "-m", slug, "Reply with exactly OK."]
        try:
            result = subprocess.run(command, cwd=root, env=probe_env, capture_output=True, text=True,
                                    stdin=subprocess.DEVNULL, timeout=90)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return result.returncode == 0 and result.stdout.strip() == "OK"


def refresh_catalog(codex: str, env: dict[str, str]) -> dict:
    config_path = Path(env.get("CODEX_HOME") or HOME / ".codex") / "config.toml"
    if not config_path.exists():
        return {"catalog": "bundled", "added": [], "updated": [], "unavailable": []}
    config = tomllib.loads(config_path.read_text())
    configured = config.get("model_catalog_json")
    if not configured:
        return {"catalog": "bundled", "added": [], "updated": [], "unavailable": []}
    catalog_path = Path(configured).expanduser()
    if not catalog_path.is_absolute():
        catalog_path = config_path.parent / catalog_path
    before = catalog_path.read_bytes()
    current_payload = json.loads(before)
    current = catalog_models(before.decode())
    bundled = catalog_models(subprocess.run([codex, "debug", "models", "--bundled"],
                                             env=env, capture_output=True, text=True, check=True,
                                             timeout=30).stdout)
    bundled_by_slug = {m["slug"]: m for m in bundled}
    managed_path = STATE_DIR / "managed-models.json"
    managed = json.loads(managed_path.read_text()) if managed_path.exists() else {}
    next_managed, refreshed, updated = {}, [], []
    for model in current:
        slug = model["slug"]
        previous_hash = managed.get(slug)
        if previous_hash and model_digest(model) == previous_hash:
            latest = bundled_by_slug.get(slug, model)
            refreshed.append(latest)
            next_managed[slug] = model_digest(latest)
            if latest != model:
                updated.append(slug)
        else:
            refreshed.append(model)  # A user edit releases this entry from automatic management.
    legacy = [m for m in refreshed if m["slug"] not in next_managed]
    candidates = new_models(bundled, refreshed, legacy)
    accepted, unavailable = [], []
    for candidate in candidates:
        slug = candidate["slug"]
        overlay = {"models": [candidate, *refreshed]}
        if probe_model(codex, slug, overlay, config, env):
            accepted.append(candidate)
            next_managed[slug] = model_digest(candidate)
        else:
            unavailable.append(slug)
    if accepted or updated:
        if digest(catalog_path.read_bytes()) != digest(before):
            raise RuntimeError("model catalog changed during refresh")
        backup = catalog_path.with_name(catalog_path.name + ".before-code-anywhere")
        if not backup.exists():
            backup.write_bytes(before)
            backup.chmod(catalog_path.stat().st_mode & 0o777)
        atomic_json(catalog_path, {**current_payload, "models": [*accepted, *refreshed]},
                    catalog_path.stat().st_mode & 0o777)
    if next_managed != managed:
        atomic_json(managed_path, next_managed)
    return {"catalog": str(catalog_path), "added": [m["slug"] for m in accepted],
            "updated": updated, "unavailable": unavailable}


def run(force: bool = False) -> int:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with (STATE_DIR / "run.lock").open("w") as lock:
        if not force:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                print("Codex freshness check already running")
                return 0
        else:
            fcntl.flock(lock, fcntl.LOCK_EX)
        state_path = STATE_DIR / "status.json"
        previous = json.loads(state_path.read_text()) if state_path.exists() else {}
        if not force and time.time() - previous.get("checked_at_epoch", 0) < INTERVAL:
            print("Codex freshness check still current")
            return 0
        env = cli_env()
        codex = shutil.which("codex", path=env.get("PATH"))
        if not codex:
            raise RuntimeError("Codex CLI not found")
        update = subprocess.run([codex, "update"], env=env, capture_output=True, text=True,
                                stdin=subprocess.DEVNULL, timeout=360)
        if update.returncode:
            raise RuntimeError(f"codex update failed (exit {update.returncode})")
        version = subprocess.run([codex, "--version"], env=env, capture_output=True, text=True,
                                 check=True, timeout=15).stdout.strip()
        catalog = refresh_catalog(codex, env)
        now = time.time()
        state = {"checked_at": datetime.fromtimestamp(now, timezone.utc).isoformat(),
                 "checked_at_epoch": now, "version": version, **catalog}
        atomic_json(state_path, state)
        print(f"{version}; added: {', '.join(catalog['added']) or 'none'}; "
              f"updated: {', '.join(catalog.get('updated', [])) or 'none'}; "
              f"unavailable: {', '.join(catalog['unavailable']) or 'none'}")
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Update Codex and validate newly bundled models")
    parser.add_argument("--force", action="store_true", help="run even if checked within six hours")
    args = parser.parse_args()
    try:
        return run(args.force)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, RuntimeError) as exc:
        print(f"Codex freshness check failed: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
