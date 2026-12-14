"""Versioned IPC contracts shared by Telegram Gateway and workers."""

from .protocol import (
    PROTOCOL_VERSION,
    BotApiRequest,
    InboundUpdate,
    ProtocolError,
    WorkerHealth,
    WorkerTarget,
)

__all__ = [
    "PROTOCOL_VERSION",
    "BotApiRequest",
    "InboundUpdate",
    "ProtocolError",
    "WorkerHealth",
    "WorkerTarget",
]
