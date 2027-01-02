"""Long-polling Telegram Gateway process with worker-aware offset handling."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence

from telegram.error import InvalidToken, RetryAfter, TelegramError, TimedOut

from .dispatcher import DispatchStatus, UpdateDispatcher
from .routing import GatewayRouter


log = logging.getLogger("code-anywhere.telegram-gateway")
POLL_TIMEOUT = 10
MAX_BACKOFF = 30.0


class GatewayService:
    def __init__(self, bot, dispatcher: UpdateDispatcher, bot_api_server) -> None:
        self.bot = bot
        self.dispatcher = dispatcher
        self.router: GatewayRouter = dispatcher.router
        self.bot_api_server = bot_api_server
        self.personal = None

    async def start(self) -> None:
        await self.bot.initialize()
        try:
            await self.bot_api_server.start()
            await self.bot.delete_webhook(drop_pending_updates=False)
        except BaseException:
            await self.bot_api_server.close()
            await self.bot.shutdown()
            raise

    async def close(self) -> None:
        try:
            await self.bot_api_server.close()
        finally:
            await self.bot.shutdown()

    async def handle_updates(self, updates: Sequence, offset: int | None) -> tuple[int | None, bool]:
        """Return the next safe offset and whether all updates were handled."""
        for update in updates:
            raw_update = update.to_dict()
            if self.personal:
                decision = await self.personal.accept(self, raw_update)
                if decision == "skip":
                    offset = update.update_id + 1
                    continue
                if decision == "retry":
                    return offset, False
            result = await self.dispatcher.dispatch(raw_update)
            if result.status is DispatchStatus.RETRY:
                return offset, False
            if result.status is DispatchStatus.UNAVAILABLE:
                route = result.route
                if route.chat_id is not None:
                    await self.bot.send_message(
                        chat_id=route.chat_id,
                        message_thread_id=route.thread_id,
                        text=self.router.unavailable_text(route),
                    )
                # Dispatcher releases failed delivery.  The fallback (or the
                # lack of a replyable chat) is now the terminal handling.
                if self.dispatcher.dedupe.claim(route.update_id):
                    self.dispatcher.dedupe.complete(route.update_id)
            offset = update.update_id + 1
        return offset, True

    async def poll_forever(self) -> None:
        offset: int | None = None
        backoff = 0.0
        consecutive_errors = 0
        allowed = ["message", "callback_query", "stopped_message_generation"]
        log.info("Telegram Gateway polling started")
        while True:
            try:
                updates = await self.bot.get_updates(
                    offset=offset,
                    timeout=POLL_TIMEOUT,
                    allowed_updates=allowed,
                )
                offset, handled = await self.handle_updates(updates, offset)
                if not handled:
                    await asyncio.sleep(1)
                    continue
            except asyncio.CancelledError:
                raise
            except InvalidToken:
                log.critical("BOT_TOKEN is invalid; Telegram Gateway stopped")
                raise
            except RetryAfter as exc:
                delay = exc.retry_after.total_seconds() if hasattr(exc.retry_after, "total_seconds") else float(exc.retry_after)
                backoff = delay + 0.5
                log.warning("Telegram rate limited Gateway; retrying in %.1fs", backoff)
            except TimedOut:
                backoff = 0.0
            except TelegramError as exc:
                consecutive_errors += 1
                backoff = 1.0 if backoff == 0 else min(MAX_BACKOFF, backoff * 1.5)
                log.warning("Gateway Telegram error (%d): %s", consecutive_errors, exc)
            except Exception as exc:
                consecutive_errors += 1
                backoff = 1.0 if backoff == 0 else min(MAX_BACKOFF, backoff * 1.5)
                log.error(
                    "Gateway unexpected error (%d): %s",
                    consecutive_errors,
                    exc,
                    exc_info=True,
                )
            else:
                if consecutive_errors:
                    log.info("Gateway recovered after %d errors", consecutive_errors)
                consecutive_errors = 0
                backoff = 0.0
            await asyncio.sleep(backoff)
