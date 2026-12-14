"""Small, JSON-safe IPC envelopes used across Code Anywhere processes.

The envelopes deliberately contain Telegram's raw payload.  The Gateway owns
transport concerns, while workers can continue to let python-telegram-bot
decode updates and Bot API results without a second lossy schema.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any, Mapping


PROTOCOL_VERSION = 1


class ProtocolError(ValueError):
    """Raised when an IPC envelope is malformed or from an unknown version."""


class WorkerTarget(str, Enum):
    GUARDIAN = "guardian"
    RUNTIME = "runtime"


def _require_version(payload: Mapping[str, Any]) -> None:
    version = payload.get("version")
    if version != PROTOCOL_VERSION:
        raise ProtocolError(
            f"unsupported IPC protocol version {version!r}; expected {PROTOCOL_VERSION}"
        )


@dataclass(frozen=True, slots=True)
class InboundUpdate:
    """One Telegram update routed by the Gateway to exactly one worker."""

    update_id: int
    target: WorkerTarget
    raw_update: dict[str, Any]
    idempotency_key: str
    chat_id: int | None = None
    thread_id: int | None = None
    user_id: int | None = None
    version: int = PROTOCOL_VERSION
    kind: str = "inbound_update"

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["target"] = self.target.value
        return payload

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "InboundUpdate":
        _require_version(payload)
        if payload.get("kind") != "inbound_update":
            raise ProtocolError("not an inbound_update envelope")
        try:
            update_id = payload["update_id"]
            target = WorkerTarget(payload["target"])
            raw_update = payload["raw_update"]
            idempotency_key = payload["idempotency_key"]
        except (KeyError, TypeError, ValueError) as exc:
            raise ProtocolError(f"invalid inbound_update envelope: {exc}") from exc
        if not isinstance(update_id, int) or isinstance(update_id, bool):
            raise ProtocolError("update_id must be an integer")
        if not isinstance(raw_update, dict):
            raise ProtocolError("raw_update must be an object")
        if not isinstance(idempotency_key, str) or not idempotency_key:
            raise ProtocolError("idempotency_key must be a non-empty string")
        return cls(
            update_id=update_id,
            target=target,
            raw_update=dict(raw_update),
            idempotency_key=idempotency_key,
            chat_id=payload.get("chat_id"),
            thread_id=payload.get("thread_id"),
            user_id=payload.get("user_id"),
        )


@dataclass(frozen=True, slots=True)
class BotApiRequest:
    """A worker request for the Gateway to execute one real Bot API call.

    ``parameters`` stays JSON-safe.  Binary parts are referenced by IDs and
    transferred separately by the IPC transport, so the protocol does not
    assume that every Bot API request is JSON-only.
    """

    request_id: str
    method: str
    parameters: dict[str, Any]
    file_ids: tuple[str, ...] = ()
    version: int = PROTOCOL_VERSION
    kind: str = "bot_api_request"

    @property
    def idempotency_key(self) -> str:
        return f"bot-api:{self.request_id}"

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["file_ids"] = list(self.file_ids)
        return payload

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "BotApiRequest":
        _require_version(payload)
        if payload.get("kind") != "bot_api_request":
            raise ProtocolError("not a bot_api_request envelope")
        request_id = payload.get("request_id")
        method = payload.get("method")
        parameters = payload.get("parameters")
        file_ids = payload.get("file_ids", [])
        if not isinstance(request_id, str) or not request_id:
            raise ProtocolError("request_id must be a non-empty string")
        if not isinstance(method, str) or not method:
            raise ProtocolError("method must be a non-empty string")
        if not isinstance(parameters, dict):
            raise ProtocolError("parameters must be an object")
        if not isinstance(file_ids, list) or not all(isinstance(item, str) for item in file_ids):
            raise ProtocolError("file_ids must be a string array")
        return cls(request_id, method, dict(parameters), tuple(file_ids))


@dataclass(frozen=True, slots=True)
class WorkerHealth:
    worker: WorkerTarget
    ready: bool
    detail: str = ""
    version: int = PROTOCOL_VERSION
    kind: str = "worker_health"

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["worker"] = self.worker.value
        return payload

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "WorkerHealth":
        _require_version(payload)
        if payload.get("kind") != "worker_health":
            raise ProtocolError("not a worker_health envelope")
        try:
            worker = WorkerTarget(payload["worker"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ProtocolError(f"invalid worker_health envelope: {exc}") from exc
        ready = payload.get("ready")
        detail = payload.get("detail", "")
        if not isinstance(ready, bool):
            raise ProtocolError("ready must be a boolean")
        if not isinstance(detail, str):
            raise ProtocolError("detail must be a string")
        return cls(worker=worker, ready=ready, detail=detail)
