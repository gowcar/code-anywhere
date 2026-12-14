"""Versioned IPC contracts shared by Telegram Gateway and workers."""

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

__all__ = [
    "PROTOCOL_VERSION",
    "BotApiRequest",
    "InboundUpdate",
    "GatewayRequest",
    "ProtocolError",
    "RpcError",
    "RpcResponse",
    "UnixRpcServer",
    "WorkerHealth",
    "WorkerTarget",
]
