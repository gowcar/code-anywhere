"""Versioned IPC contracts shared by Telegram Gateway and workers."""

from .dedupe import UpdateDeduplicator
from .protocol import (
    PROTOCOL_VERSION,
    BotApiRequest,
    InboundUpdate,
    ProtocolError,
    WorkerHealth,
    WorkerTarget,
)
from .telegram_request import GatewayRequest
from .unix_rpc import RpcError, RpcResponse, UnixRpcServer
from .worker_updates import WorkerUpdateServer, send_worker_update

__all__ = [
    "PROTOCOL_VERSION",
    "BotApiRequest",
    "InboundUpdate",
    "GatewayRequest",
    "ProtocolError",
    "RpcError",
    "RpcResponse",
    "UnixRpcServer",
    "UpdateDeduplicator",
    "WorkerHealth",
    "WorkerTarget",
    "WorkerUpdateServer",
    "send_worker_update",
]
