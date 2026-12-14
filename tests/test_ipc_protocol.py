import unittest

from src.ipc import BotApiRequest, InboundUpdate, ProtocolError, WorkerHealth, WorkerTarget


class ProtocolTests(unittest.TestCase):
    def test_inbound_update_round_trip(self):
        original = InboundUpdate(
            update_id=42,
            target=WorkerTarget.GUARDIAN,
            raw_update={"update_id": 42, "message": {"text": "hello"}},
            idempotency_key="telegram-update:42",
            chat_id=7,
            thread_id=9,
            user_id=11,
        )
        self.assertEqual(InboundUpdate.from_dict(original.to_dict()), original)

    def test_rejects_unknown_protocol_version(self):
        with self.assertRaises(ProtocolError):
            InboundUpdate.from_dict({"version": 99, "kind": "inbound_update"})

    def test_bot_api_request_preserves_file_references(self):
        original = BotApiRequest(
            request_id="req-1",
            method="sendDocument",
            parameters={"chat_id": 7, "document": "attach://document"},
            file_ids=("document",),
        )
        parsed = BotApiRequest.from_dict(original.to_dict())
        self.assertEqual(parsed, original)
        self.assertEqual(parsed.idempotency_key, "bot-api:req-1")

    def test_worker_health_round_trip(self):
        original = WorkerHealth(WorkerTarget.RUNTIME, True, "ready")
        self.assertEqual(WorkerHealth.from_dict(original.to_dict()), original)


if __name__ == "__main__":
    unittest.main()
