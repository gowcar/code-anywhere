"""Length-prefixed Unix-socket RPC with streaming binary attachments."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import struct
import tempfile
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO


_LENGTH = struct.Struct("!Q")
_CHUNK_SIZE = 256 * 1024
DEFAULT_MAX_HEADER = 4 * 1024 * 1024
DEFAULT_MAX_ATTACHMENT = 64 * 1024 * 1024
DEFAULT_MAX_TOTAL_ATTACHMENTS = 128 * 1024 * 1024


class RpcError(RuntimeError):
    pass


@dataclass(slots=True)
class PreparedAttachment:
    name: str
    filename: str
    mimetype: str
    size: int
    file: BinaryIO

    @classmethod
    async def from_field_tuple(
        cls,
        name: str,
        field: tuple[str, bytes | BinaryIO, str],
    ) -> "PreparedAttachment":
        filename, content, mimetype = field
        spool = tempfile.SpooledTemporaryFile(max_size=2 * 1024 * 1024, mode="w+b")

        def copy() -> int:
            if isinstance(content, bytes):
                spool.write(content)
            else:
                while chunk := content.read(_CHUNK_SIZE):
                    spool.write(chunk)
            size = spool.tell()
            spool.seek(0)
            return size

        try:
            size = await asyncio.to_thread(copy)
        except BaseException:
            spool.close()
            raise
        return cls(name=name, filename=filename, mimetype=mimetype, size=size, file=spool)

    def close(self) -> None:
        self.file.close()


@dataclass(slots=True)
class ReceivedAttachment:
    name: str
    filename: str
    mimetype: str
    size: int
    file: BinaryIO

    @property
    def field_tuple(self) -> tuple[str, BinaryIO, str]:
        self.file.seek(0)
        return self.filename, self.file, self.mimetype

    def close(self) -> None:
        self.file.close()


@dataclass(frozen=True, slots=True)
class RpcResponse:
    status_code: int
    payload: bytes


async def _read_json_header(
    reader: asyncio.StreamReader,
    *,
    max_header: int,
) -> dict[str, Any]:
    raw_size = await reader.readexactly(_LENGTH.size)
    size = _LENGTH.unpack(raw_size)[0]
    if size > max_header:
        raise RpcError(f"RPC header too large: {size} bytes")
    raw_header = await reader.readexactly(size)
    try:
        header = json.loads(raw_header)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RpcError("invalid RPC JSON header") from exc
    if not isinstance(header, dict):
        raise RpcError("RPC header must be an object")
    return header


async def _write_json_header(writer: asyncio.StreamWriter, header: Mapping[str, Any]) -> None:
    raw = json.dumps(header, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    writer.write(_LENGTH.pack(len(raw)))
    writer.write(raw)
    await writer.drain()


async def call_unix_rpc(
    socket_path: str | Path,
    header: Mapping[str, Any],
    attachments: Sequence[PreparedAttachment] = (),
    *,
    timeout: float | None = 60.0,
    max_header: int = DEFAULT_MAX_HEADER,
) -> RpcResponse:
    """Make one request per connection; attachment bytes never enter JSON."""
    if "attachments" in header:
        raise ValueError("attachments is a reserved RPC header key")
    wire_header = dict(header)
    wire_header["attachments"] = [
        {
            "name": item.name,
            "filename": item.filename,
            "mimetype": item.mimetype,
            "size": item.size,
        }
        for item in attachments
    ]

    async def exchange() -> RpcResponse:
        reader, writer = await asyncio.open_unix_connection(str(socket_path))
        try:
            await _write_json_header(writer, wire_header)
            for item in attachments:
                item.file.seek(0)
                remaining = item.size
                while remaining:
                    chunk = await asyncio.to_thread(item.file.read, min(_CHUNK_SIZE, remaining))
                    if not chunk:
                        raise RpcError(f"attachment {item.name!r} ended early")
                    writer.write(chunk)
                    remaining -= len(chunk)
                    await writer.drain()

            response_header = await _read_json_header(reader, max_header=max_header)
            status_code = response_header.get("status_code")
            payload_size = response_header.get("payload_size")
            if not isinstance(status_code, int) or not isinstance(payload_size, int):
                raise RpcError("invalid RPC response header")
            payload = await reader.readexactly(payload_size)
            return RpcResponse(status_code=status_code, payload=payload)
        finally:
            writer.close()
            await writer.wait_closed()

    if timeout is None:
        return await exchange()
    return await asyncio.wait_for(exchange(), timeout=timeout)


RpcHandler = Callable[
    [dict[str, Any], Mapping[str, ReceivedAttachment]],
    Awaitable[RpcResponse],
]


class UnixRpcServer:
    def __init__(
        self,
        socket_path: str | Path,
        handler: RpcHandler,
        *,
        max_header: int = DEFAULT_MAX_HEADER,
        max_attachment: int = DEFAULT_MAX_ATTACHMENT,
        max_total_attachments: int = DEFAULT_MAX_TOTAL_ATTACHMENTS,
    ) -> None:
        self.socket_path = Path(socket_path)
        self.handler = handler
        self.max_header = max_header
        self.max_attachment = max_attachment
        self.max_total_attachments = max_total_attachments
        self._server: asyncio.AbstractServer | None = None
        self._socket_inode: int | None = None

    async def start(self) -> None:
        self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            mode = self.socket_path.lstat().st_mode
        except FileNotFoundError:
            pass
        else:
            if not stat.S_ISSOCK(mode):
                raise RpcError(f"refusing to replace non-socket path: {self.socket_path}")
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_unix_connection(str(self.socket_path)), timeout=0.5
                )
            except (ConnectionRefusedError, FileNotFoundError):
                self.socket_path.unlink()
            except (OSError, asyncio.TimeoutError) as exc:
                raise RpcError(f"cannot verify existing RPC socket: {self.socket_path}") from exc
            else:
                del reader
                writer.close()
                await writer.wait_closed()
                raise RpcError(f"RPC socket is already active: {self.socket_path}")
        self._server = await asyncio.start_unix_server(self._handle, path=self.socket_path)
        os.chmod(self.socket_path, 0o600)
        self._socket_inode = self.socket_path.stat().st_ino

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        try:
            mode = self.socket_path.lstat().st_mode
        except FileNotFoundError:
            return
        if stat.S_ISSOCK(mode) and self.socket_path.stat().st_ino == self._socket_inode:
            self.socket_path.unlink()
        self._socket_inode = None

    async def __aenter__(self) -> "UnixRpcServer":
        await self.start()
        return self

    async def __aexit__(self, *_args: object) -> None:
        await self.close()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        received: dict[str, ReceivedAttachment] = {}
        try:
            header = await _read_json_header(reader, max_header=self.max_header)
            descriptors = header.pop("attachments", [])
            if not isinstance(descriptors, list):
                raise RpcError("attachments descriptor must be an array")
            total = 0
            for descriptor in descriptors:
                if not isinstance(descriptor, dict):
                    raise RpcError("invalid attachment descriptor")
                name = descriptor.get("name")
                filename = descriptor.get("filename")
                mimetype = descriptor.get("mimetype")
                size = descriptor.get("size")
                if (
                    not isinstance(name, str)
                    or not name
                    or name in received
                    or not isinstance(filename, str)
                    or not isinstance(mimetype, str)
                    or not isinstance(size, int)
                    or isinstance(size, bool)
                    or size < 0
                    or size > self.max_attachment
                ):
                    raise RpcError("invalid attachment metadata")
                total += size
                if total > self.max_total_attachments:
                    raise RpcError("total RPC attachments are too large")
                spool = tempfile.SpooledTemporaryFile(max_size=2 * 1024 * 1024, mode="w+b")
                remaining = size
                while remaining:
                    chunk = await reader.readexactly(min(_CHUNK_SIZE, remaining))
                    spool.write(chunk)
                    remaining -= len(chunk)
                spool.seek(0)
                received[name] = ReceivedAttachment(name, filename, mimetype, size, spool)
            response = await self.handler(header, received)
        except Exception as exc:
            response = RpcResponse(
                status_code=500,
                payload=json.dumps(
                    {"ok": False, "error_code": 500, "description": f"Gateway IPC error: {exc}"},
                    separators=(",", ":"),
                ).encode("utf-8"),
            )
        try:
            try:
                await _write_json_header(
                    writer,
                    {"status_code": response.status_code, "payload_size": len(response.payload)},
                )
                writer.write(response.payload)
                await writer.drain()
            except (ConnectionError, BrokenPipeError):
                pass
        finally:
            for item in received.values():
                item.close()
            writer.close()
            try:
                await writer.wait_closed()
            except (ConnectionError, BrokenPipeError):
                pass
