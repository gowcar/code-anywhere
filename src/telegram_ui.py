"""Shared private drafts for CLI and future event runtimes.

Only public response deltas belong in append/replace. Empty text uses native
Thinking animation. Adapters stop drafts before persisting completed messages;
terminal reasoning is never scraped or exposed.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field

from telegram.error import BadRequest

log = logging.getLogger("code-anywhere.telegram-ui")
KEEPALIVE = 10.0
UPDATE_GAP = 0.6


def new_draft_id(topic_id: int) -> int:
    # The Gateway can route a native Stop even when Telegram omits thread_id.
    return topic_id * 1000 + time.time_ns() % 999 + 1


def preview_tail(text: str) -> str:
    """Telegram counts UTF-16 units, including both halves of emoji."""
    return text.encode("utf-16-le")[-8000:].decode("utf-16-le", errors="ignore")


@dataclass
class Draft:
    bot: object
    chat_id: int
    topic_id: int
    draft_id: int
    text: str = ""
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task | None = None


class PrivateDrafts:
    def __init__(self):
        self.turns: dict[int, Draft] = {}

    def begin(self, bot, chat_id: int, topic_id: int) -> bool:
        if chat_id <= 0:
            return False
        current = self.turns.get(topic_id)
        if current and current.task and not current.task.done():
            return True
        self.stop(topic_id)
        draft = Draft(bot, chat_id, topic_id, new_draft_id(topic_id))
        self.turns[topic_id] = draft
        draft.task = asyncio.create_task(self._run(draft), name=f"ca:private-draft:{topic_id}")
        return True

    def append(self, topic_id: int, delta: str) -> None:
        """Accept a real public text delta from a runtime adapter, e.g. SSE."""
        draft = self.turns.get(topic_id)
        if draft:
            draft.text = preview_tail(draft.text + delta)
            draft.changed.set()

    def replace(self, topic_id: int, text: str) -> None:
        draft = self.turns.get(topic_id)
        if draft:
            draft.text = preview_tail(text)
            draft.changed.set()

    def stop(self, topic_id: int) -> asyncio.Task | None:
        draft = self.turns.pop(topic_id, None)
        if draft and draft.task:
            draft.task.cancel()
            return draft.task
        return None

    async def pause(self, topic_id: int) -> None:
        task = self.stop(topic_id)
        if task:
            await asyncio.gather(task, return_exceptions=True)

    async def preview(self, bot, chat_id: int, topic_id: int, text: str) -> None:
        """Preview a complete public CLI block without inventing token deltas."""
        await self.pause(topic_id)
        if chat_id <= 0:
            return
        try:
            await bot.send_message_draft(
                chat_id=chat_id, message_thread_id=topic_id,
                draft_id=new_draft_id(topic_id),
                text=preview_tail(text), api_kwargs={"can_stop": False},
            )
        except Exception:
            log.debug("Draft preview unavailable topic=%s", topic_id, exc_info=True)

    async def close(self) -> None:
        tasks = [task for tid in list(self.turns) if (task := self.stop(tid))]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(self, draft: Draft) -> None:
        try:
            while self.turns.get(draft.topic_id) is draft:
                draft.changed.clear()
                started = time.monotonic()
                try:
                    await draft.bot.send_message_draft(
                        chat_id=draft.chat_id, message_thread_id=draft.topic_id,
                        draft_id=draft.draft_id, text=draft.text,
                        api_kwargs={"can_stop": True, "keep_on_stop": False},
                    )
                except BadRequest:
                    log.debug("Private drafts unsupported topic=%s", draft.topic_id, exc_info=True)
                    return
                except Exception:
                    log.debug("Private draft transport failed topic=%s", draft.topic_id, exc_info=True)
                delay = max(0, UPDATE_GAP - (time.monotonic() - started))
                if delay:
                    await asyncio.sleep(delay)
                try:
                    await asyncio.wait_for(draft.changed.wait(), timeout=KEEPALIVE)
                except asyncio.TimeoutError:
                    pass
        except asyncio.CancelledError:
            pass


drafts = PrivateDrafts()
