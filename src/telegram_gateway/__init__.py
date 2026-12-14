"""Telegram transport, routing and reliability boundary."""

from .dedupe import UpdateDeduplicator
from .routing import GatewayRouter, RoutedUpdate, extract_route

__all__ = ["GatewayRouter", "RoutedUpdate", "UpdateDeduplicator", "extract_route"]
