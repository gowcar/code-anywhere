"""Execute worker Bot API RPCs with the Gateway's real token and transport."""

from __future__ import annotations

import re
import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from telegram.request import BaseRequest

from src.ipc.unix_rpc import ReceivedAttachment, RpcResponse


_METHOD = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
_GATEWAY_ONLY_METHODS = {"getUpdates", "setWebhook", "deleteWebhook", "logOut", "close"}


@dataclass(slots=True)
class _ProxyRequestData:
    json_parameters: dict[str, str]
    multipart_data: dict[str, tuple[str, Any, str]]


class BotApiProxy:
    def __init__(
        self,
        token: str,
        request: BaseRequest,
        *,
        api_base_url: str = "https://api.telegram.org",
        file_base_url: str = "https://api.telegram.org/file",
    ) -> None:
        self.token = token
        self.request = request
        self.api_base_url = api_base_url.rstrip("/")
        self.file_base_url = file_base_url.rstrip("/")
        self._thread_locks: dict[tuple, asyncio.Lock] = {}

    async def initialize(self) -> None:
        await self.request.initialize()

    async def shutdown(self) -> None:
        await self.request.shutdown()

    async def handle(
        self,
        header: dict[str, Any],
        attachments: Mapping[str, ReceivedAttachment],
    ) -> RpcResponse:
        if header.get("kind") != "bot_api_request":
            raise ValueError("unsupported Gateway RPC kind")
        operation = header.get("operation")
        resource = header.get("resource")
        parameters = header.get("parameters")
        if not isinstance(resource, str) or not resource:
            raise ValueError("missing Bot API resource")
        if not isinstance(parameters, dict) or not all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in parameters.items()
        ):
            raise ValueError("Bot API parameters must be string pairs")

        if operation == "bot_api":
            if not _METHOD.fullmatch(resource):
                raise ValueError("invalid Bot API method")
            if resource in _GATEWAY_ONLY_METHODS:
                raise ValueError(f"Bot API method {resource} is reserved for Telegram Gateway")
            url = f"{self.api_base_url}/bot{self.token}/{resource}"
            data = _ProxyRequestData(
                json_parameters=dict(parameters),
                multipart_data={name: item.field_tuple for name, item in attachments.items()},
            )
            if resource in {"sendMessageDraft", "sendMessage"}:
                key = (parameters.get("chat_id"), parameters.get("message_thread_id"))
                async with self._thread_locks.setdefault(key, asyncio.Lock()):
                    status, payload = await self.request.do_request(url, "POST", data)  # type: ignore[arg-type]
            else:
                status, payload = await self.request.do_request(url, "POST", data)  # type: ignore[arg-type]
        elif operation == "file_download":
            if parameters or attachments or resource.startswith("/") or ".." in resource.split("/"):
                raise ValueError("invalid Telegram file download request")
            safe_path = quote(resource, safe="/")
            url = f"{self.file_base_url}/bot{self.token}/{safe_path}"
            status, payload = await self.request.do_request(url, "GET")
        else:
            raise ValueError("unsupported Bot API operation")
        return RpcResponse(status_code=status, payload=payload)
