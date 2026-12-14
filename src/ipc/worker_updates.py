"""Reliable Gateway-to-Worker update delivery over Unix RPC."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

from .protocol import InboundUpdate, WorkerTarget
from .dedupe import UpdateDeduplicator
from .unix_rpc import ReceivedAttachment, RpcResponse, UnixRpcServer, call_unix_rpc


UpdateProcessor = Callable[[dict[str, Any]], Awaitable[None]]


async def send_worker_update(
    socket_path: str | Path,
    envelope: InboundUpdate,
    *,
    timeout: float | None = 60.0,
) -> bool:
    response = await call_unix_rpc(socket_path, envelope.to_dict(), timeout=timeout)
    if not 200 <= response.status_code < 300:
        raise RuntimeError(
            f"worker rejected update {envelope.update_id}: {response.payload.decode(errors='replace')}"
        )
    payload = json.loads(response.payload)
    return bool(payload.get("result", {}).get("duplicate"))


class WorkerUpdateServer:
    """Ack only after the worker processor finishes and records completion."""

    def __init__(
        self,
        worker: WorkerTarget,
        socket_path: str | Path,
        state_path: str | Path,
        processor: UpdateProcessor,
    ) -> None:
        self.worker = worker
        self.processor = processor
        self.dedupe = UpdateDeduplicator(state_path)
        self.rpc = UnixRpcServer(socket_path, self._handle)

    async def start(self) -> None:
        await self.rpc.start()

    async def close(self) -> None:
        try:
            await self.rpc.close()
        finally:
            self.dedupe.close()

    async def _handle(
        self,
        header: dict[str, Any],
        attachments: Mapping[str, ReceivedAttachment],
    ) -> RpcResponse:
        if attachments:
            raise ValueError("inbound Telegram updates cannot contain RPC attachments")
        envelope = InboundUpdate.from_dict(header)
        if envelope.target is not self.worker:
            raise ValueError(
                f"update for {envelope.target.value} reached {self.worker.value} worker"
            )
        if not self.dedupe.claim(envelope.update_id):
            if self.dedupe.status(envelope.update_id) == "complete":
                return self._ack(envelope.update_id, duplicate=True)
            return RpcResponse(
                409,
                json.dumps(
                    {
                        "ok": False,
                        "error_code": 409,
                        "description": f"update {envelope.update_id} is still being processed",
                    },
                    separators=(",", ":"),
                ).encode(),
            )
        try:
            await self.processor(envelope.raw_update)
        except BaseException:
            self.dedupe.release(envelope.update_id)
            raise
        self.dedupe.complete(envelope.update_id)
        return self._ack(envelope.update_id, duplicate=False)

    @staticmethod
    def _ack(update_id: int, *, duplicate: bool) -> RpcResponse:
        return RpcResponse(
            200,
            json.dumps(
                {"ok": True, "result": {"update_id": update_id, "duplicate": duplicate}},
                separators=(",", ":"),
            ).encode(),
        )
