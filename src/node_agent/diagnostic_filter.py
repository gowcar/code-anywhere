"""Read fixed SeaTalk Desktop logs on the paired host and return metadata."""

import argparse
from collections import deque
from datetime import datetime
import json
import os
import re
import stat

LOGS = ("connection.jsonl", "renderer-diagnostics.jsonl")
NUMERIC = frozenset({
    "command", "status", "elapsedMs", "code", "errorCode", "exitCode", "count",
    "accepted", "restarts", "consecutiveFailures", "sessionCount", "blank",
    "sqliteReady", "hasStore", "hasHome",
})
TOKENS = frozenset({
    "event", "method", "phase", "status", "code", "errorCode", "reason", "level",
    "loginStatus", "syncPhase", "frameReady",
})
TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,39}\Z")
ROUTES = frozenset({"/request", "/events", "/status", "/health", "/healthz"})
MAX_FILE_BYTES = 3 * 1024 * 1024
MAX_EVENTS_PER_LOG = 100


def parse_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def diagnostic(row, filename, start, end):
    if not isinstance(row, dict) or not isinstance(row.get("at"), str):
        return None
    try:
        at = parse_time(row["at"])
    except ValueError:
        return None
    if at.utcoffset() is None or not start <= at <= end:
        return None
    route = row.get("path")
    if isinstance(route, str) and route in {"/status", "/events"} and row.get("status") == 200:
        return None
    result = {"at": at.isoformat(), "log": filename}
    for key in NUMERIC | TOKENS:
        value = row.get(key)
        if key in NUMERIC and type(value) in {int, float, bool}:
            result[key] = value
        elif key in TOKENS and isinstance(value, str) and TOKEN.fullmatch(value):
            result[key] = value
    if isinstance(route, str) and route in ROUTES:
        result["path"] = route
    return result


def _read_log(folder, filename, start, end, events):
    try:
        fd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as handle:
        metadata = os.fstat(handle.fileno())
        if not stat.S_ISREG(metadata.st_mode):
            raise PermissionError("Expected a regular diagnostic file")
        if start is not None:
            for raw in handle.read(MAX_FILE_BYTES).splitlines():
                try:
                    event = diagnostic(json.loads(raw), filename, start, end)
                except ValueError:
                    continue
                if event is not None:
                    events.append(event)
        return {"file": filename, "bytes": metadata.st_size}


def read_logs(directory, start=None, end=None):
    files, events = [], []
    folder = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for name in LOGS:
            recent = deque(maxlen=MAX_EVENTS_PER_LOG)
            for filename in (name + ".1", name):
                info = _read_log(folder, filename, start, end, recent)
                if info is not None:
                    files.append(info)
            events.extend(recent)
    finally:
        os.close(folder)
    if not files:
        raise FileNotFoundError("No allowed SeaTalk diagnostic files")
    return {"files": files, "events": sorted(events, key=lambda row: parse_time(row["at"]))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory")
    parser.add_argument("--start", type=parse_time)
    parser.add_argument("--end", type=parse_time)
    args = parser.parse_args()
    print(json.dumps(read_logs(args.directory, args.start, args.end), allow_nan=False))


if __name__ == "__main__":
    main()
