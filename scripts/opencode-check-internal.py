#!/usr/bin/env python3
"""Verify the private HTTPS entrance, then notify the existing Guardian Thread.

Does not approve workflows, change DNS, disable TLS validation, or start models.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
from pathlib import Path
import ssl
import sys
import time
import urllib.request
from urllib.parse import urlsplit


def probe(url, password, session_id):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username:
        raise ValueError("HTTPS without embedded credentials is required")
    authorization = "Basic " + base64.b64encode(("opencode:" + password).encode()).decode()

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, request, *args, **kwargs):
            return None

    # Do not forward the server password to a redirect destination, or report
    # HTTPS success after an accidental downgrade to a plain HTTP entrance.
    opener = urllib.request.build_opener(NoRedirect, urllib.request.HTTPSHandler(context=ssl.create_default_context()))

    def get(path):
        request = urllib.request.Request(url.rstrip("/") + path, headers={"Authorization": authorization})
        # urllib's normal context verifies the trust chain and hostname.
        with opener.open(request, timeout=10) as response:
            return response.status, response.headers.get("Content-Type", ""), response.read()

    status, kind, body = get("/")
    if status != 200 or "text/html" not in kind or b"OpenCode" not in body:
        raise RuntimeError("WebUI response did not pass validation")
    status, _, body = get("/api/session/" + session_id)
    if status != 200 or json.loads(body)["data"]["id"] != session_id:
        raise RuntimeError("Shared session response did not pass validation")
    return {"ready": True, "url": url, "session": session_id,
            "tls_verified": True, "webui": True, "shared_session": True, "checked_at": int(time.time())}


async def notify(url):
    # Only Gateway possesses the real Bot Token. Use the same IPC as Workers.
    os.environ["CODE_ANYWHERE_NO_BOT_TOKEN"] = "1"
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from telegram import Bot
    from src import config
    from src.ipc import GatewayRequest

    async with Bot("0:CODE_ANYWHERE_WORKER", request=GatewayRequest(config.GATEWAY_BOT_API_SOCKET)) as bot:
        message = await bot.send_message(
            chat_id=config.CHAT_ID, message_thread_id=config.GUARDIAN_THREAD_ID,
            text=f"内网 OpenCode HTTPS 已通过可信证书、WebUI 和共享 session 的实际校验：{url}\n"
                 "与外网和「Work Code Anywhere · OpenCode」Topic 使用同一会话。",
        )
        return message.message_id


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="https://codeanywhere.buddy.shopee.io")
    parser.add_argument("--session", default="ses_work_ca_20261214")
    parser.add_argument("--password-file", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--notify", action="store_true")
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    password = args.password_file.read_text().strip()
    # During automatic startup keep the TLS proxy running while the independent
    # engine recovers. A backend outage must not repeatedly restart ingress.
    deadline = time.monotonic() if args.check_only else float("inf")
    while True:
        try:
            result = probe(args.url, password, args.session)
            break
        except Exception as exc:
            print(f"HTTPS verification pending ({type(exc).__name__})", flush=True)
            if time.monotonic() >= deadline:
                return 1
            time.sleep(10)
    previous = {}
    if args.report.exists():
        try:
            previous = json.loads(args.report.read_text())
        except (OSError, ValueError):
            pass
    result["notified"] = previous.get("notified", False) and previous.get("url") == args.url
    if args.notify and not result["notified"]:
        try:
            result["telegram_message_id"] = asyncio.run(notify(args.url))
            result["notified"] = True
        except Exception as exc:
            # A Gateway outage must not stop the independently healthy ingress.
            print(f"HTTPS ready; notification pending ({type(exc).__name__})", flush=True)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.report.with_suffix(".tmp")
    temporary.write_text(json.dumps(result, indent=2) + "\n")
    temporary.chmod(0o600)
    temporary.replace(args.report)
    print("HTTPS certificate, WebUI, and shared-session verification passed", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
