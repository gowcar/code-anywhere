"""Route, deliver and acknowledge Telegram updates without losing restart state."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Mapping

from src.ipc import WorkerTarget
from src.ipc.worker_updates import send_worker_update

from .dedupe import UpdateDeduplicator
from .routing import GatewayRouter, RoutedUpdate


class DispatchStatus(str, Enum):
    DELIVERED = "delivered"
    DUPLICATE = "duplicate"
    RETRY = "retry"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class DispatchResult:
    status: DispatchStatus
    route: RoutedUpdate
    detail: str = ""


class UpdateDispatcher:
    def __init__(
        self,
        router: GatewayRouter,
        dedupe: UpdateDeduplicator,
        worker_sockets: Mapping[WorkerTarget, str | Path],
        *,
        timeout: float = 60.0,
    ) -> None:
        self.router = router
        self.dedupe = dedupe
        self.worker_sockets = {
            worker: Path(path) for worker, path in worker_sockets.items()
        }
        self.timeout = timeout

    async def dispatch(self, raw_update: Mapping[str, Any]) -> DispatchResult:
        route = self.router.route(raw_update)
        if not self.dedupe.claim(route.update_id):
            if self.dedupe.status(route.update_id) == "complete":
                return DispatchResult(DispatchStatus.DUPLICATE, route)
            return DispatchResult(
                DispatchStatus.RETRY,
                route,
                f"update {route.update_id} still has an active delivery lease",
            )
        socket_path = self.worker_sockets.get(route.target)
        if socket_path is None:
            self.dedupe.release(route.update_id)
            return DispatchResult(
                DispatchStatus.UNAVAILABLE,
                route,
                f"no socket configured for {route.target.value}",
            )
        try:
            worker_duplicate = await send_worker_update(
                socket_path,
                route.envelope(raw_update),
                timeout=self.timeout,
            )
        except Exception as exc:
            self.dedupe.release(route.update_id)
            self.router.set_ready(route.target, False)
            return DispatchResult(DispatchStatus.UNAVAILABLE, route, str(exc))
        self.dedupe.complete(route.update_id)
        self.router.set_ready(route.target, True)
        status = DispatchStatus.DUPLICATE if worker_duplicate else DispatchStatus.DELIVERED
        return DispatchResult(status, route)
