"""Pure Telegram Update inspection and Guardian/Runtime routing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from src.ipc import InboundUpdate, ProtocolError, WorkerTarget


@dataclass(frozen=True, slots=True)
class RoutedUpdate:
    update_id: int
    chat_id: int | None
    thread_id: int | None
    user_id: int | None
    target: WorkerTarget
    update_type: str

    def envelope(self, raw_update: Mapping[str, Any]) -> InboundUpdate:
        return InboundUpdate(
            update_id=self.update_id,
            target=self.target,
            raw_update=dict(raw_update),
            idempotency_key=f"telegram-update:{self.update_id}",
            chat_id=self.chat_id,
            thread_id=self.thread_id,
            user_id=self.user_id,
        )


def _integer(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _message_route(payload: Mapping[str, Any]) -> tuple[int | None, int | None, int | None]:
    chat = payload.get("chat")
    sender = payload.get("from")
    chat_id = _integer(chat.get("id")) if isinstance(chat, Mapping) else None
    user_id = _integer(sender.get("id")) if isinstance(sender, Mapping) else None
    return chat_id, _integer(payload.get("message_thread_id")), user_id


def extract_route(raw_update: Mapping[str, Any], guardian_thread_id: int) -> RoutedUpdate:
    """Extract a stable route from supported Telegram update shapes.

    Callback queries inherit their route from the callback message.  Native
    stopped-generation updates carry chat/thread fields directly.  Unknown
    update kinds are still valid and go to Runtime with nullable metadata so
    adding a Telegram update type never crashes the Gateway polling loop.
    """

    update_id = _integer(raw_update.get("update_id"))
    if update_id is None:
        raise ProtocolError("Telegram update_id must be an integer")

    chat_id = thread_id = user_id = None
    update_type = "unknown"

    for key in ("message", "edited_message", "channel_post", "edited_channel_post"):
        payload = raw_update.get(key)
        if isinstance(payload, Mapping):
            update_type = key
            chat_id, thread_id, user_id = _message_route(payload)
            break
    else:
        callback = raw_update.get("callback_query")
        stopped = raw_update.get("stopped_message_generation")
        if isinstance(callback, Mapping):
            update_type = "callback_query"
            message = callback.get("message")
            if isinstance(message, Mapping):
                chat_id, thread_id, _ = _message_route(message)
            sender = callback.get("from")
            user_id = _integer(sender.get("id")) if isinstance(sender, Mapping) else None
        elif isinstance(stopped, Mapping):
            update_type = "stopped_message_generation"
            chat = stopped.get("chat")
            chat_id = _integer(chat.get("id")) if isinstance(chat, Mapping) else None
            thread_id = _integer(stopped.get("message_thread_id"))
            if thread_id is None:
                draft_id = _integer(stopped.get("draft_id"))
                if draft_id is not None and draft_id >= 1000:
                    thread_id = draft_id // 1000
            sender = stopped.get("from")
            user_id = _integer(sender.get("id")) if isinstance(sender, Mapping) else None

    target = (
        WorkerTarget.GUARDIAN
        if thread_id is not None and thread_id == guardian_thread_id
        else WorkerTarget.RUNTIME
    )
    return RoutedUpdate(update_id, chat_id, thread_id, user_id, target, update_type)


class GatewayRouter:
    """Route updates and expose a deterministic unavailable-worker reply."""

    def __init__(self, guardian_thread_id: int) -> None:
        self.guardian_thread_id = guardian_thread_id
        self._ready = {WorkerTarget.GUARDIAN: False, WorkerTarget.RUNTIME: False}

    def set_ready(self, worker: WorkerTarget, ready: bool) -> None:
        self._ready[worker] = ready

    def route(self, raw_update: Mapping[str, Any]) -> RoutedUpdate:
        return extract_route(raw_update, self.guardian_thread_id)

    def is_ready(self, route: RoutedUpdate) -> bool:
        return self._ready[route.target]

    @staticmethod
    def unavailable_text(route: RoutedUpdate) -> str:
        if route.target is WorkerTarget.GUARDIAN:
            return "Guardian 暂时离线，Telegram Gateway 仍在运行；请稍后重试。"
        return "项目 Runtime 暂时离线，Telegram Gateway 仍在运行；请稍后重试。"
