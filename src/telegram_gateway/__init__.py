"""Telegram transport, routing and reliability boundary."""

from .dedupe import UpdateDeduplicator
from .dispatcher import DispatchResult, DispatchStatus, UpdateDispatcher
from .routing import GatewayRouter, RoutedUpdate, extract_route

__all__ = [
    "DispatchResult",
    "DispatchStatus",
    "GatewayRouter",
    "RoutedUpdate",
    "UpdateDeduplicator",
    "UpdateDispatcher",
    "extract_route",
]
