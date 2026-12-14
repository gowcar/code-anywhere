import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from src.ipc import UpdateDeduplicator, WorkerTarget
from src.telegram_gateway.dispatcher import DispatchResult, DispatchStatus
from src.telegram_gateway.routing import GatewayRouter
from src.telegram_gateway.service import GatewayService


class FakeUpdate:
    def __init__(self, update_id, raw):
        self.update_id = update_id
        self.raw = raw

    def to_dict(self):
        return self.raw


class FakeDispatcher:
    def __init__(self, router, dedupe, results):
        self.router = router
        self.dedupe = dedupe
        self.results = list(results)

    async def dispatch(self, _raw):
        return self.results.pop(0)


class GatewayServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_delivered_update_advances_offset(self):
        with tempfile.TemporaryDirectory() as directory:
            dedupe = UpdateDeduplicator(Path(directory) / "gateway.sqlite3")
            try:
                router = GatewayRouter(7)
                route = router.route({"update_id": 10, "message": {"message_thread_id": 7}})
                dispatcher = FakeDispatcher(
                    router, dedupe, [DispatchResult(DispatchStatus.DELIVERED, route)]
                )
                bot = SimpleNamespace(send_message=AsyncMock())
                service = GatewayService(bot, dispatcher, SimpleNamespace())
                offset, handled = await service.handle_updates(
                    [FakeUpdate(10, {"update_id": 10})], None
                )
                self.assertEqual((offset, handled), (11, True))
                bot.send_message.assert_not_awaited()
            finally:
                dedupe.close()

    async def test_retry_does_not_advance_offset(self):
        with tempfile.TemporaryDirectory() as directory:
            dedupe = UpdateDeduplicator(Path(directory) / "gateway.sqlite3")
            try:
                router = GatewayRouter(7)
                route = router.route({"update_id": 11, "message": {"message_thread_id": 7}})
                dispatcher = FakeDispatcher(
                    router, dedupe, [DispatchResult(DispatchStatus.RETRY, route)]
                )
                service = GatewayService(SimpleNamespace(), dispatcher, SimpleNamespace())
                offset, handled = await service.handle_updates(
                    [FakeUpdate(11, {"update_id": 11})], 11
                )
                self.assertEqual((offset, handled), (11, False))
            finally:
                dedupe.close()

    async def test_unavailable_worker_gets_thread_reply_and_terminal_ack(self):
        with tempfile.TemporaryDirectory() as directory:
            dedupe = UpdateDeduplicator(Path(directory) / "gateway.sqlite3")
            try:
                router = GatewayRouter(7)
                raw = {
                    "update_id": 12,
                    "message": {
                        "chat": {"id": 42},
                        "message_thread_id": 7,
                        "from": {"id": 99},
                    },
                }
                route = router.route(raw)
                dispatcher = FakeDispatcher(
                    router,
                    dedupe,
                    [DispatchResult(DispatchStatus.UNAVAILABLE, route, "offline")],
                )
                bot = SimpleNamespace(send_message=AsyncMock())
                service = GatewayService(bot, dispatcher, SimpleNamespace())
                offset, handled = await service.handle_updates([FakeUpdate(12, raw)], None)
                self.assertEqual((offset, handled), (13, True))
                bot.send_message.assert_awaited_once_with(
                    chat_id=42,
                    message_thread_id=7,
                    text=router.unavailable_text(route),
                )
                self.assertEqual(dedupe.status(12), "complete")
            finally:
                dedupe.close()


if __name__ == "__main__":
    unittest.main()
