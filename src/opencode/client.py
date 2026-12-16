"""Small client for the pinned OpenCode v2 HTTP/SSE contract.

The event feed is volatile. Consumers must reconcile completed messages over
HTTP after reconnecting; Last-Event-ID does not provide replay on this server.
"""
from __future__ import annotations

import base64
import json
from contextlib import asynccontextmanager
from urllib.parse import quote, urlsplit

import aiohttp


class OpenCodeError(RuntimeError):
    def __init__(self, status: int, tag: str):
        # Responses/config/model objects may contain provider credentials.
        # Never include response bodies or authorization headers in exceptions.
        self.status = status
        super().__init__(f"OpenCode HTTP {status} ({tag})")


class OpenCodeClient:
    def __init__(self, url: str, password: str, *, session=None):
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username:
            raise ValueError("Expected an HTTP(S) server URL without embedded credentials")
        if not password:
            raise ValueError("An OpenCode server password is required")
        self.url = url.rstrip("/")
        self.password = password
        self.http = session
        self.owned = session is None

    async def __aenter__(self):
        if self.http is None:
            self.http = aiohttp.ClientSession(
                headers={"Authorization": "Basic " + base64.b64encode(("opencode:" + self.password).encode()).decode()},
                timeout=aiohttp.ClientTimeout(total=30),
                # Tool/public events can exceed aiohttp's default 128 KiB line
                # limit. The SSE decoder enforces its own 8 MiB frame budget.
                read_bufsize=8 * 1024 * 1024,
            )
        return self

    async def __aexit__(self, *exc):
        if self.owned and self.http:
            await self.http.close()
            self.http = None

    async def request(self, method, path, *, body=None, params=None, timeout=None):
        options = {'timeout': aiohttp.ClientTimeout(total=timeout)} if timeout is not None else {}
        async with self.http.request(method, self.url + path, json=body, params=params, **options) as response:
            if response.status >= 400:
                # Only the status is safe to report; even upstream error messages
                # can contain model request payloads and keys.
                raise OpenCodeError(response.status, "request failed")
            if response.status == 204:
                return None
            return await response.json()

    async def info(self):
        return await self.request("GET", "/api/info")

    async def create_session(self, session_id, directory, title=None, *, model=None, metadata=None, permissions=None):
        body = {"id": session_id, "location": {"directory": directory}}
        if title is not None:
            body['title'] = title
        if model:
            body["model"] = model
        if metadata:
            body["metadata"] = metadata
        if permissions is not None:
            body['permissions'] = permissions
        return (await self.request("POST", "/api/session", body=body))["data"]

    async def session(self, session_id):
        return (await self.request("GET", f"/api/session/{quote(session_id, safe='')}"))["data"]

    async def prompt(self, session_id, text, message_id, *, files=None):
        body = {"id": message_id, "text": text}
        if files:
            body["files"] = files
        return await self.request("POST", f"/api/session/{quote(session_id, safe='')}/prompt", body=body)

    async def interrupt(self, session_id):
        # resume=false prevents a queued steering item restarting after Stop.
        return await self.request("POST", f"/api/session/{quote(session_id, safe='')}/interrupt",
                                  params={"resume": "false"})

    async def messages(self, session_id):
        params = {"order": "asc", "limit": "100"}
        while True:
            result = await self.request("GET", f"/api/session/{quote(session_id, safe='')}/message", params=params)
            for message in result["data"]:
                yield message
            cursor = result.get("cursor", {}).get("next")
            if not cursor:
                break
            params = {"cursor": cursor, "limit": "100"}

    @asynccontextmanager
    async def events(self):
        timeout = aiohttp.ClientTimeout(total=None, sock_connect=15, sock_read=45)
        async with self.http.get(self.url + "/api/event", timeout=timeout,
                                 headers={"Accept": "text/event-stream"}) as response:
            if response.status != 200:
                raise OpenCodeError(response.status, "event stream failed")
            yield decode_sse(response.content)


async def decode_sse(content):
    """Decode SSE frames across arbitrary TCP/UTF-8 boundaries and CRLF lines."""
    data = []
    size = 0
    async for raw in content:
        line = raw.decode("utf-8").rstrip("\r\n")
        if not line:
            if data:
                event = json.loads("\n".join(data))
                if not isinstance(event, dict) or not isinstance(event.get("type"), str):
                    raise ValueError("Invalid OpenCode event")
                yield event
            data, size = [], 0
        elif line.startswith("data:"):
            value = line[5:].removeprefix(" ")
            size += len(raw)
            if size > 8 * 1024 * 1024:
                raise ValueError("OpenCode event exceeds 8 MiB")
            data.append(value)
    # EOF without a frame terminator is a truncated frame, never a complete event.
