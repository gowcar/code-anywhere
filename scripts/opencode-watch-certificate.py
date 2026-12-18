#!/usr/bin/env python3
"""Watch the served private TLS certificate and alert Guardian before expiry.

This monitor never downloads keys, changes certificates, or claims renewal.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import socket
import ssl
import sys
import time


def expiry_status(expires_at, now):
    days = (expires_at - now) / 86400
    if days <= 0:
        return "expired"
    for limit, status in [(3, "critical"), (7, "urgent"), (14, "warning")]:
        if days <= limit:
            return status
    return "healthy"


def should_notify(current, previous):
    status = current["status"]
    if status == "healthy":
        return previous.get("last_notified_status") not in {None, "healthy"}
    return (previous.get("last_notified_status") != status
            or current["checked_at"] - previous.get("last_notified_at", 0) >= 86400)


def probe(host, port, now):
    context = ssl.create_default_context()
    with socket.create_connection((host, port), timeout=10) as connection:
        with context.wrap_socket(connection, server_hostname=host) as tls:
            cert = tls.getpeercert()
    expires_at = ssl.cert_time_to_seconds(cert["notAfter"])
    return {"status": expiry_status(expires_at, now), "hostname": host, "checked_at": now,
            "expires_at": expires_at, "days_left": round((expires_at - now) / 86400, 2),
            "tls_verified": True}


def message(current):
    if current["status"] == "probe_failed":
        error = current["error_type"]
        if error == "gaierror":
            return (f"OpenCode 内网域名解析失败：{current['hostname']}。"
                    "请检查内网 DNS 和监控目标地址；此次未能检查证书。")
        if error == "SSLCertVerificationError":
            return f"OpenCode 内网 HTTPS 证书检查失败：{current['hostname']}。请检查入口证书及信任链。"
        return (f"OpenCode 内网 HTTPS 入口连接检查失败：{current['hostname']} "
                f"({error})。请检查网络及入口服务。")
    date = datetime.fromtimestamp(current["expires_at"], timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    if current["status"] == "healthy":
        return f"OpenCode 内网 HTTPS 证书检查已恢复正常，有效至 {date}。"
    action = ("请检查 ALB 绑定证书及平台续期、下发状态。"
              if current.get("certificate_manager") == "alb" else
              "请检查本机证书同步服务、SMC 授权与 OpenResty 重载状态；平台续期不等于本机已更新。")
    return (f"OpenCode 内网证书到期提醒：{current['hostname']} 剩余 {current['days_left']} 天，"
            f"有效至 {date}。{action}")


async def notify(text):
    os.environ["CODE_ANYWHERE_NO_BOT_TOKEN"] = "1"
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from telegram import Bot
    from src import config
    from src.ipc import GatewayRequest

    async with Bot("0:CODE_ANYWHERE_WORKER", request=GatewayRequest(config.GATEWAY_BOT_API_SOCKET)) as bot:
        receipt = await bot.send_message(chat_id=config.CHAT_ID, message_thread_id=config.GUARDIAN_THREAD_ID,
                                         text=text)
        return receipt.message_id


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hostname", required=True)
    parser.add_argument("--port", type=int, default=443)
    parser.add_argument("--certificate-manager", choices=["alb", "local"], required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--notify", action="store_true")
    args = parser.parse_args()
    previous = {}
    try:
        previous = json.loads(args.report.read_text())
    except (OSError, ValueError):
        pass
    if (previous.get("hostname"), previous.get("port", 443), previous.get("certificate_manager")) != (
            args.hostname, args.port, args.certificate_manager):
        previous = {}
    now = int(time.time())
    try:
        current = probe(args.hostname, args.port, now)
    except Exception as exc:
        current = {"status": "probe_failed", "hostname": args.hostname, "checked_at": now,
                   "tls_verified": False, "error_type": type(exc).__name__}
    current.update(hostname=args.hostname, port=args.port, certificate_manager=args.certificate_manager)
    for key in ["last_notified_at", "last_notified_status"]:
        if key in previous:
            current[key] = previous[key]
    if args.notify and should_notify(current, previous):
        try:
            current["telegram_message_id"] = asyncio.run(notify(message(current)))
            current.update(last_notified_at=now, last_notified_status=current["status"])
        except Exception as exc:
            # Preserve the old receipt so the next timer activation retries.
            current["notification_error"] = type(exc).__name__
    args.report.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.report.with_suffix(".tmp")
    with open(temporary, "w", opener=lambda path, flags: os.open(path, flags, 0o600)) as output:
        json.dump(current, output, indent=2)
        output.write("\n")
    temporary.chmod(0o600)
    temporary.replace(args.report)
    print(f"{args.hostname}: {current['status']}; days_left={current.get('days_left', 'unknown')}")
    return int(current["status"] == "probe_failed" or "notification_error" in current)


if __name__ == "__main__":
    raise SystemExit(main())
