import json
import tempfile
import unittest
from pathlib import Path

from telegram.ext import Application, MessageHandler, filters
from telegram.request import BaseRequest

from src.ipc import WorkerTarget, WorkerUpdateServer, send_worker_update
from src.runtime import PtbWorker
from src.telegram_gateway import (
    DispatchStatus,
    GatewayRouter,
    UpdateDeduplicator,
    UpdateDispatcher,
)


def raw_update(update_id, thread_id):
    return {
        "update_id": update_id,
        "message": {
            "message_id": update_id,
            "date": 0,
            "message_thread_id": thread_id,
            "chat": {"id": 42, "type": "private"},
            "from": {"id": 99, "is_bot": False, "first_name": "User"},
            "text": "hello",
        },
    }


class WorkerDispatchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.seen = {WorkerTarget.GUARDIAN: [], WorkerTarget.RUNTIME: []}

        async def guardian(update):
            self.seen[WorkerTarget.GUARDIAN].append(update["update_id"])

        async def runtime(update):
            self.seen[WorkerTarget.RUNTIME].append(update["update_id"])

        self.sockets = {
            WorkerTarget.GUARDIAN: root / "guardian.sock",
            WorkerTarget.RUNTIME: root / "runtime.sock",
        }
        self.workers = [
            WorkerUpdateServer(
                WorkerTarget.GUARDIAN,
                self.sockets[WorkerTarget.GUARDIAN],
                root / "guardian.sqlite3",
                guardian,
            ),
            WorkerUpdateServer(
                WorkerTarget.RUNTIME,
                self.sockets[WorkerTarget.RUNTIME],
                root / "runtime.sqlite3",
                runtime,
            ),
        ]
        for worker in self.workers:
            await worker.start()
        self.gateway_dedupe = UpdateDeduplicator(root / "gateway.sqlite3")
        self.router = GatewayRouter(guardian_thread_id=4708)
        self.dispatcher = UpdateDispatcher(self.router, self.gateway_dedupe, self.sockets)

    async def asyncTearDown(self):
        self.gateway_dedupe.close()
        for worker in self.workers:
            await worker.close()
        self.temp.cleanup()

    async def test_routes_and_acks_only_after_worker_processes(self):
        guardian = await self.dispatcher.dispatch(raw_update(1, 4708))
        runtime = await self.dispatcher.dispatch(raw_update(2, 4707))
        self.assertEqual(guardian.status, DispatchStatus.DELIVERED)
        self.assertEqual(runtime.status, DispatchStatus.DELIVERED)
        self.assertEqual(self.seen[WorkerTarget.GUARDIAN], [1])
        self.assertEqual(self.seen[WorkerTarget.RUNTIME], [2])
        self.assertTrue(self.router.is_ready(guardian.route))

    async def test_gateway_and_worker_dedupe_prevent_repeat_processing(self):
        first = await self.dispatcher.dispatch(raw_update(3, 4708))
        second = await self.dispatcher.dispatch(raw_update(3, 4708))
        self.assertEqual(first.status, DispatchStatus.DELIVERED)
        self.assertEqual(second.status, DispatchStatus.DUPLICATE)
        self.assertEqual(self.seen[WorkerTarget.GUARDIAN], [3])

        # Simulate Gateway journal loss/rebuild: Worker still rejects the duplicate.
        self.gateway_dedupe.close()
        root = Path(self.temp.name)
        self.gateway_dedupe = UpdateDeduplicator(root / "new-gateway.sqlite3")
        self.dispatcher = UpdateDispatcher(self.router, self.gateway_dedupe, self.sockets)
        third = await self.dispatcher.dispatch(raw_update(3, 4708))
        self.assertEqual(third.status, DispatchStatus.DUPLICATE)
        self.assertEqual(self.seen[WorkerTarget.GUARDIAN], [3])

    async def test_unavailable_worker_is_not_marked_complete(self):
        await self.workers[0].close()
        self.workers.pop(0)
        result = await self.dispatcher.dispatch(raw_update(4, 4708))
        self.assertEqual(result.status, DispatchStatus.UNAVAILABLE)
        self.assertFalse(self.router.is_ready(result.route))
        # It can be retried immediately because the Gateway released the lease.
        again = await self.dispatcher.dispatch(raw_update(4, 4708))
        self.assertEqual(again.status, DispatchStatus.UNAVAILABLE)

    async def test_pending_gateway_lease_requests_retry_not_duplicate(self):
        self.assertTrue(self.gateway_dedupe.claim(5))
        result = await self.dispatcher.dispatch(raw_update(5, 4708))
        self.assertEqual(result.status, DispatchStatus.RETRY)
        self.assertEqual(self.seen[WorkerTarget.GUARDIAN], [])

    async def test_pending_worker_lease_is_not_acknowledged_as_duplicate(self):
        guardian = self.workers[0]
        self.assertTrue(guardian.dedupe.claim(6))
        route = self.router.route(raw_update(6, 4708))
        with self.assertRaisesRegex(RuntimeError, "still being processed"):
            await send_worker_update(
                self.sockets[WorkerTarget.GUARDIAN],
                route.envelope(raw_update(6, 4708)),
            )
        self.assertEqual(self.seen[WorkerTarget.GUARDIAN], [])


class FakeRequest(BaseRequest):
    @property
    def read_timeout(self):
        return 5.0

    async def initialize(self):
        pass

    async def shutdown(self):
        pass

    async def do_request(self, url, method, request_data=None, **_kwargs):
        del method, request_data
        if url.endswith("/getMe"):
            result = {
                "id": 123,
                "is_bot": True,
                "first_name": "Worker",
                "username": "worker_bot",
            }
        else:
            result = True
        return 200, json.dumps({"ok": True, "result": result}).encode()


class PtbWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_ptb_handler_processes_update_without_polling(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = (
                Application.builder()
                .token("123:PLACEHOLDER")
                .request(FakeRequest())
                .get_updates_request(FakeRequest())
                .build()
            )
            seen = []

            async def handle(update, _context):
                seen.append((update.update_id, update.message.text))

            app.add_handler(MessageHandler(filters.TEXT, handle))
            worker = PtbWorker(
                app,
                WorkerTarget.RUNTIME,
                root / "runtime.sock",
                root / "runtime.sqlite3",
            )
            await worker.start()
            try:
                route = GatewayRouter(guardian_thread_id=4708).route(raw_update(20, 4707))
                duplicate = await send_worker_update(
                    root / "runtime.sock",
                    route.envelope(raw_update(20, 4707)),
                )
                self.assertFalse(duplicate)
                self.assertEqual(seen, [(20, "hello")])
            finally:
                await worker.close()


if __name__ == "__main__":
    unittest.main()
