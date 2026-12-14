"""OpenCode v2 runtime integration, independent of the Guardian runtime."""

from .client import OpenCodeClient, OpenCodeError

__all__ = ["OpenCodeClient", "OpenCodeError"]
