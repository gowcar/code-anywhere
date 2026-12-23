"""Request bounded SeaTalk summaries from Buddy's credential-owning service."""

from pathlib import Path
import os
import re
import stat
from urllib.parse import urlsplit

import httpx


BUDDY_URL = "https://buddy.shopee.io"
TOKEN_FILE = Path.home() / ".config/code-anywhere/secrets/buddy-token"
PATH = "/api/v1/seatalk/conversation-summary:generate"


def summarize(messages: list[dict]) -> str:
    url = os.getenv("SEATALK_WORKER_ADMIN_SUMMARY_URL", BUDDY_URL).rstrip("/")
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.path or parsed.query or parsed.fragment):
        raise RuntimeError("Buddy summary API is not configured")
    try:
        mode = stat.S_IMODE(TOKEN_FILE.stat().st_mode)
        if mode != 0o600:
            raise RuntimeError("Buddy credential file permissions are invalid")
        token = TOKEN_FILE.read_text().strip()
    except OSError as exc:
        raise RuntimeError("Buddy credential is unavailable") from exc
    if not re.fullmatch(r"dbp_live_[A-Za-z0-9_-]{16}\.[A-Za-z0-9_-]{43}", token):
        raise RuntimeError("Buddy credential is invalid")
    entries = [{"sentAt": row.get("sentAt") if isinstance(row.get("sentAt"), int) else None,
                "sender": str(row.get("sender", ""))[:100], "text": row["text"].strip()[:500]}
               for row in messages[-30:] if isinstance(row, dict)
               and isinstance(row.get("text"), str) and row.get("summarizable") is True
               and row["text"].strip()]
    if not entries:
        return "最近消息没有可总结的文字内容。"
    try:
        response = httpx.post(url + PATH, headers={"Authorization": "Bearer " + token,
                                                  "Content-Type": "application/json"},
                              json={"messages": entries}, timeout=35, follow_redirects=False)
        if response.status_code != 200:
            raise RuntimeError("Buddy summary API unavailable")
        data = response.json()
        summary = data.get("summary")
        if not isinstance(summary, str) or not summary.strip() or len(summary) > 1600:
            raise ValueError("Invalid summary")
        return summary.strip()
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        raise RuntimeError("Buddy summary API unavailable") from exc
