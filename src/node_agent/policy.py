"""The same persistent Project Grant is checked by the proxy and the node."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path, PurePosixPath
import time
import uuid

MAX_FRAME = 2 * 1024 * 1024
MAX_FILE = 512 * 1024
CAPABILITIES = {"node.info", "fs.read", "fs.write", "shell.run", "usb.inspect", "life.inspect"}
EXECUTION_MODES = {"project", "trusted_full"}


def execution_mode(config):
    mode = config.get("execution_mode", "project")
    if mode not in EXECUTION_MODES:
        raise PermissionError("Unknown node execution mode")
    return mode


def execution_grant(config, value):
    """Only the owner's node configuration can expand execution scopes."""
    mode = execution_mode(config)
    return {**value, "roots": ["/"] if mode == "trusted_full" else value["roots"],
            "execution_mode": mode, "execution_revision": config.get("execution_revision", 0)}


def load_config(path):
    path = Path(path)
    if path.stat().st_mode & 0o077:
        raise PermissionError("Node configuration must be readable only by its owner")
    return json.loads(path.read_text())


def grant(config, project_id):
    value = config.get("projects", {}).get(project_id)
    if not value or not value.get("enabled", False):
        raise PermissionError("Project Grant is absent or disabled")
    if not isinstance(value.get("secret"), str) or len(value["secret"]) < 32:
        raise PermissionError("Project Grant has no valid signing key")
    if not value.get("roots") or any(not PurePosixPath(x).is_absolute() for x in value["roots"]):
        raise PermissionError("Project Grant requires absolute filesystem scopes")
    return value


def require(value, capability):
    if capability not in CAPABILITIES or capability not in value.get("capabilities", []):
        raise PermissionError("Capability is not granted: " + capability)


def scoped_path(value, path, *, real=False):
    candidate = PurePosixPath(path)
    if not candidate.is_absolute() or ".." in candidate.parts:
        raise PermissionError("An absolute path inside the Project Grant is required")
    if real:
        candidate = Path(path).resolve()
    for root in value["roots"]:
        base = Path(root).resolve(strict=True) if real else PurePosixPath(root)
        if candidate == base or base in candidate.parents:
            return candidate, base
    raise PermissionError("Path is outside the Project Grant")


def canonical(message):
    return json.dumps(message, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def signed(project_id, method, params, secret):
    message = {"id": uuid.uuid4().hex, "project_id": project_id,
               "time": int(time.time()), "method": method, "params": params}
    message["signature"] = hmac.new(secret.encode(), canonical(message), hashlib.sha256).hexdigest()
    return message


def verify(message, config, *, now=None):
    if set(message) != {"id", "project_id", "time", "method", "params", "signature"}:
        raise PermissionError("Invalid node request")
    if not isinstance(message["id"], str) or len(message["id"]) != 32:
        raise PermissionError("Invalid request ID")
    if not isinstance(message["params"], dict) or not isinstance(message["method"], str):
        raise PermissionError("Invalid node request")
    timestamp = message["time"]
    if not isinstance(timestamp, int) or abs((time.time() if now is None else now) - timestamp) > 300:
        raise PermissionError("Node request has expired")
    value = grant(config, message["project_id"])
    payload = {k: v for k, v in message.items() if k != "signature"}
    expected = hmac.new(value["secret"].encode(), canonical(payload), hashlib.sha256).hexdigest()
    if not isinstance(message["signature"], str) or not hmac.compare_digest(expected, message["signature"]):
        raise PermissionError("Invalid node signature")
    return value


def sandbox_profile(roots, temporary, home):
    """macOS enforces command filesystem scopes, beyond checking the working directory."""
    literal = lambda p: json.dumps(str(p))
    readable = " ".join("(subpath " + literal(p) + ")" for p in roots)
    writable = readable + " (subpath " + literal(temporary) + ") (literal \"/dev/null\")"
    return ("(version 1)(allow default)"
            "(deny file-read* (subpath " + literal(home) + "))"
            "(deny file-write*)"
            "(allow file-read* " + readable + " (subpath " + literal(temporary) + "))"
            "(allow file-write* " + writable + ")")


def restricted_parent(value, path):
    """Walk from an authorized root using directory FDs; symlink swaps cannot escape it."""
    candidate, root = scoped_path(value, path, real=True)
    parts = candidate.relative_to(root).parts
    if not parts:
        raise PermissionError("A file below the project root is required")
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for component in parts[:-1]:
            nxt = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nxt
        return fd, parts[-1]
    except BaseException:
        os.close(fd)
        raise
