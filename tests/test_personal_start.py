import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from src import config
from src.ipc import WorkerTarget
from src.telegram_gateway.personal import PersonalChat, await_binding, owner
from src.telegram_gateway.routing import GatewayRouter


class PersonalTests(unittest.IsolatedAsyncioTestCase):
    async def test_contact(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, CODE_ANYWHERE_PRIVATE_CHAT="1"):
            file = Path(tmp, "config.env")
            file.write_text("CHAT_ID=7\nALLOWED_USERS=7\n")
            with patch.multiple(config, CONFIG_FILE=file, CHAT_ID=7, ALLOWED_USERS={7}, GUARDIAN_THREAD_ID=None):
                chat = PersonalChat(owner())
                bot = AsyncMock()
                bot.create_forum_topic.return_value = SimpleNamespace(message_thread_id=15)
                dispatcher = SimpleNamespace(worker_sockets={WorkerTarget.RUNTIME: Path(tmp, "runtime.sock")})
                service = SimpleNamespace(router=GatewayRouter(-1), bot=bot, dispatcher=dispatcher)

                def update(uid, cid, text="/start"):
                    return {"update_id": 5, "message": {"chat": {"id": cid}, "from": {"id": uid}, "text": text}}

                for uid, cid in [(8, 8), (8, 7), (7, -1)]:
                    self.assertEqual(await chat.accept(service, update(uid, cid)), "skip")
                bot.create_forum_topic.assert_not_called()
                self.assertEqual(await chat.accept(service, update(7, 7)), "skip")
                await await_binding()
                self.assertEqual(config.GUARDIAN_THREAD_ID, 15)
                self.assertEqual(service.router.guardian_thread_id, 15)
                self.assertEqual(await chat.accept(service, update(7, 7, "hello")), "retry")
                bot.create_forum_topic.assert_awaited_once()
                self.assertEqual(file.stat().st_mode & 0o777, 0o600)

    async def test_reject_shared_list(self):
        with patch.dict(os.environ, CODE_ANYWHERE_PRIVATE_CHAT="1"), \
                patch.multiple(config, CHAT_ID=7, ALLOWED_USERS={7, 8}):
            with self.assertRaises(ValueError):
                owner()
