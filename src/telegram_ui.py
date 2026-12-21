"""Shared private drafts for CLI and future event runtimes.

Only public response deltas belong in append/replace. Until text arrives, use a
visible pending label: some Telegram clients render empty drafts as blank bubbles.
Adapters stop drafts before persisting completed messages;
terminal reasoning is never scraped or exposed.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field

from telegram import KeyboardButton, ReplyKeyboardMarkup
from telegram.error import BadRequest

log = logging.getLogger("code-anywhere.telegram-ui")
KEEPALIVE = 10.0
UPDATE_GAP = 0.6
PENDING_TEXT = "⏳ 正在处理…"
STOP_TEXT = "⏹ 中断"
SCREEN_TEXT = "📸 看终端"
_CONTEXT_USED = r"(?:\d{1,3}%|—)"
_MODEL_KEY = re.compile(rf"⚙️ [^\n]{{1,41}}·[^\n]{{1,14}}· ?(?:{_CONTEXT_USED}|context\({_CONTEXT_USED}\))")
_LEGACY_MODEL_KEY = re.compile(rf"[^,\n]{{1,23}},[^,\n]{{1,12}},context\({_CONTEXT_USED}\)")


def is_model_key(text: str | None) -> bool:
    return bool(text and (_MODEL_KEY.fullmatch(text) or _LEGACY_MODEL_KEY.fullmatch(text)))


def project_keyboard(model=None, effort=None, context_used=None):
    used = "—" if context_used is None else f"{max(0, min(100, context_used))}%"
    name = " ".join((model or "模型").split())[:40] or "模型"
    strength = " ".join((effort or "默认").split())[:12] or "默认"
    label = f"⚙️ {name}·{strength}·{used}"
    return ReplyKeyboardMarkup([[KeyboardButton(label), KeyboardButton(SCREEN_TEXT), KeyboardButton(STOP_TEXT)]],
                               resize_keyboard=True, is_persistent=True,
                               input_field_placeholder="在当前项目对话")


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
    pending_text: str = PENDING_TEXT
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

    def set_pending_text(self, topic_id: int, text: str) -> None:
        """Update the activity label independently of streaming reply text."""
        draft = self.turns.get(topic_id)
        if draft and draft.pending_text != text:
            draft.pending_text = text
            if not draft.text.strip():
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

    async def pause_placeholder(self, topic_id: int) -> None:
        """A visible status card replaces pending text, never public deltas."""
        draft = self.turns.get(topic_id)
        if draft is not None and not draft.text.strip():
            await self.pause(topic_id)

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
                        draft_id=draft.draft_id,
                        text=draft.text if draft.text.strip() else draft.pending_text,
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
