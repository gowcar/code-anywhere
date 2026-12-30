"""Telegram offset cannot pass an ordinary text turn before durable handoff."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src import polling


class PollReceiptTests(unittest.IsolatedAsyncioTestCase):
    def test_only_routed_text_needs_receipt(self):
        message = SimpleNamespace(text="hello", chat=SimpleNamespace(type="private"))
        update = SimpleNamespace(message=message)
        self.assertTrue(polling._needs_durable_receipt(update))
        message.text = "/status"
        self.assertFalse(polling._needs_durable_receipt(update))
        message.text = "hello"
        message.chat.type = "group"
        self.assertFalse(polling._needs_durable_receipt(update))

    async def test_text_offset_advances_after_outbox_ack(self):
        update = SimpleNamespace(update_id=11, message=SimpleNamespace(
            text="hello", chat=SimpleNamespace(type="private")))
        offsets = []

        async def get_updates(**kwargs):
            offsets.append(kwargs["offset"])
            if len(offsets) == 1:
                return [update]
            raise asyncio.CancelledError

        async def put(item):
            polling.mark_text_durable(item.update_id)

        app = SimpleNamespace(bot=SimpleNamespace(get_updates=get_updates),
                              update_queue=SimpleNamespace(put=put))
        with self.assertRaises(asyncio.CancelledError):
            await polling.poll_forever(app)
        self.assertEqual(offsets, [None, 12])
        self.assertEqual(polling._text_receipts, {})

    async def test_unacknowledged_text_keeps_telegram_offset(self):
        update = SimpleNamespace(update_id=11, message=SimpleNamespace(
            text="hello", chat=SimpleNamespace(type="private")))
        offsets = []

        async def get_updates(**kwargs):
            offsets.append(kwargs["offset"])
            if len(offsets) == 1:
                return [update]
            raise asyncio.CancelledError

        async def put(item):
            pass

        async def timed_out(waiter, timeout):
            waiter.close()
            raise asyncio.TimeoutError

        app = SimpleNamespace(bot=SimpleNamespace(get_updates=get_updates),
                              update_queue=SimpleNamespace(put=put))
        with patch.object(polling.asyncio, "wait_for", new=timed_out):
            with self.assertRaises(asyncio.CancelledError):
                await polling.poll_forever(app)
        self.assertEqual(offsets, [None, None])
        self.assertEqual(polling._text_receipts, {})


if __name__ == "__main__":
    unittest.main()
