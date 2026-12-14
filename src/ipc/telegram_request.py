"""python-telegram-bot transport that delegates all network I/O to the Gateway."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit
from uuid import uuid4

from telegram.request import BaseRequest, RequestData

from .unix_rpc import PreparedAttachment, call_unix_rpc


_API_PATH = re.compile(r"(?:^|/)bot[^/]+/([^/]+)$")
_FILE_PATH = re.compile(r"(?:^|/)file/bot[^/]+/(.+)$")


class GatewayRequest(BaseRequest):
    """Keep the Bot Token and Telegram network access out of worker processes."""

    def __init__(self, socket_path: str | Path, *, request_timeout: float = 60.0) -> None:
        self.socket_path = Path(socket_path)
        self.request_timeout = request_timeout
        self._initialized = False

    @property
    def read_timeout(self) -> float:
        return self.request_timeout

    async def initialize(self) -> None:
        self._initialized = True

    async def shutdown(self) -> None:
        self._initialized = False

    @staticmethod
    def _operation(url: str) -> tuple[str, str]:
        path = unquote(urlsplit(url).path)
        if match := _FILE_PATH.search(path):
            return "file_download", match.group(1)
        if match := _API_PATH.search(path):
            return "bot_api", match.group(1)
        raise ValueError("unsupported Telegram request URL")

    async def do_request(
        self,
        url: str,
        method: str,
        request_data: RequestData | None = None,
        read_timeout: Any = BaseRequest.DEFAULT_NONE,
        write_timeout: Any = BaseRequest.DEFAULT_NONE,
        connect_timeout: Any = BaseRequest.DEFAULT_NONE,
        pool_timeout: Any = BaseRequest.DEFAULT_NONE,
    ) -> tuple[int, bytes]:
        del read_timeout, write_timeout, connect_timeout, pool_timeout
        if not self._initialized:
            raise RuntimeError("GatewayRequest is not initialized")
        operation, resource = self._operation(url)
        if operation == "file_download" and method != "GET":
            raise ValueError("Telegram file downloads must use GET")
        if operation == "bot_api" and method != "POST":
            raise ValueError("Telegram Bot API calls must use POST")

        attachments: list[PreparedAttachment] = []
        try:
            if request_data:
                for name, field in request_data.multipart_data.items():
                    attachments.append(await PreparedAttachment.from_field_tuple(name, field))
            response = await call_unix_rpc(
                self.socket_path,
                {
                    "kind": "bot_api_request",
                    "request_id": uuid4().hex,
                    "operation": operation,
                    "resource": resource,
                    "parameters": request_data.json_parameters if request_data else {},
                },
                attachments,
                timeout=self.request_timeout,
            )
            return response.status_code, response.payload
        finally:
            for item in attachments:
                item.close()
