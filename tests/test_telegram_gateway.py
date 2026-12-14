import tempfile
import unittest
from pathlib import Path

from src.ipc import ProtocolError, WorkerTarget
from src.telegram_gateway import GatewayRouter, UpdateDeduplicator, extract_route


class RoutingTests(unittest.TestCase):
    def test_routes_guardian_message(self):
        route = extract_route({
            "update_id": 10,
            "message": {
                "message_id": 1,
                "message_thread_id": 4708,
                "chat": {"id": 42, "type": "private"},
                "from": {"id": 99},
            },
        }, guardian_thread_id=4708)
        self.assertEqual(route.target, WorkerTarget.GUARDIAN)
        self.assertEqual((route.chat_id, route.thread_id, route.user_id), (42, 4708, 99))
        self.assertEqual(route.envelope({"update_id": 10}).idempotency_key, "telegram-update:10")

    def test_routes_callback_by_its_message_thread(self):
        route = extract_route({
            "update_id": 11,
            "callback_query": {
                "id": "callback",
                "from": {"id": 100},
                "message": {
                    "message_id": 2,
                    "message_thread_id": 4708,
                    "chat": {"id": 42, "type": "private"},
                },
            },
        }, guardian_thread_id=4708)
        self.assertEqual(route.target, WorkerTarget.GUARDIAN)
        self.assertEqual(route.update_type, "callback_query")
        self.assertEqual(route.user_id, 100)

    def test_routes_stopped_generation(self):
        route = extract_route({
            "update_id": 12,
            "stopped_message_generation": {
                "chat": {"id": 42, "type": "private"},
                "message_thread_id": 4708,
                "draft_id": 4708,
            },
        }, guardian_thread_id=4708)
        self.assertEqual(route.target, WorkerTarget.GUARDIAN)
        self.assertEqual(route.update_type, "stopped_message_generation")

    def test_all_messages_and_other_threads_stay_on_runtime(self):
        for thread_id in (None, 4707):
            message = {"chat": {"id": 42, "type": "private"}, "from": {"id": 99}}
            if thread_id is not None:
                message["message_thread_id"] = thread_id
            route = extract_route({"update_id": 13, "message": message}, 4708)
            self.assertEqual(route.target, WorkerTarget.RUNTIME)

    def test_unknown_update_does_not_crash_gateway(self):
        route = extract_route({"update_id": 14, "poll_answer": {"poll_id": "x"}}, 4708)
        self.assertEqual(route.target, WorkerTarget.RUNTIME)
        self.assertEqual(route.update_type, "unknown")

    def test_invalid_update_id_is_rejected(self):
        with self.assertRaises(ProtocolError):
            extract_route({"update_id": "14", "message": {}}, 4708)

    def test_worker_readiness_and_error_text_are_independent(self):
        router = GatewayRouter(4708)
        guardian = router.route({"update_id": 1, "message": {"message_thread_id": 4708}})
        runtime = router.route({"update_id": 2, "message": {"message_thread_id": 9}})
        self.assertFalse(router.is_ready(guardian))
        router.set_ready(WorkerTarget.GUARDIAN, True)
        self.assertTrue(router.is_ready(guardian))
        self.assertFalse(router.is_ready(runtime))
        self.assertIn("Guardian", router.unavailable_text(guardian))
        self.assertIn("Runtime", router.unavailable_text(runtime))


class DedupeTests(unittest.TestCase):
    def test_completed_claim_survives_reopen_and_trims_old_updates(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "gateway.sqlite3"
            with UpdateDeduplicator(path, keep=2) as dedupe:
                self.assertTrue(dedupe.claim(1))
                self.assertFalse(dedupe.claim(1))
                dedupe.complete(1)
                self.assertTrue(dedupe.claim(2))
                dedupe.complete(2)
                self.assertTrue(dedupe.claim(3))
                dedupe.complete(3)
            with UpdateDeduplicator(path, keep=2) as reopened:
                self.assertFalse(reopened.claim(3))
                self.assertTrue(reopened.claim(1))

    def test_pending_update_can_be_reclaimed_after_lease(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "gateway.sqlite3"
            with UpdateDeduplicator(path) as dedupe:
                self.assertTrue(dedupe.claim(9))
                self.assertEqual(dedupe.status(9), "pending")
                self.assertFalse(dedupe.claim(9, lease_seconds=60))
            with UpdateDeduplicator(path) as reopened:
                self.assertTrue(reopened.claim(9, lease_seconds=0))
                reopened.complete(9)
                self.assertEqual(reopened.status(9), "complete")

    def test_release_allows_immediate_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            with UpdateDeduplicator(Path(directory) / "gateway.sqlite3") as dedupe:
                self.assertTrue(dedupe.claim(10))
                dedupe.release(10)
                self.assertTrue(dedupe.claim(10))


if __name__ == "__main__":
    unittest.main()
