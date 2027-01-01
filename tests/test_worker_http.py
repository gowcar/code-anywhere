import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from aiohttp import web, TCPConnector
from src import config
from src.worker_http import worker_client


class WorkerHttpTest(unittest.IsolatedAsyncioTestCase):
    async def test_private_workers(self):
        with TemporaryDirectory() as folder, patch.object(config, "IPC_DIR", Path(folder)), \
                patch.dict(os.environ, CODE_ANYWHERE_PRIVATE_API="1"):
            for role, port in [("guardian", config.GUARDIAN_PORT), ("runtime", config.RUNTIME_BOT_PORT)]:
                async def health(request):
                    return web.Response(text=role)
                app = web.Application()
                app.router.add_get("/health", health)
                runner = web.AppRunner(app)
                await runner.setup()
                try:
                    await web.UnixSite(runner, str(Path(folder, role + "-api.sock"))).start()
                    async with worker_client(port, 3) as client:
                        async with client.get(f"http://127.0.0.1:{port}/health") as response:
                            self.assertEqual(await response.text(), role)
                finally:
                    await runner.cleanup()
            with self.assertRaises(ValueError):
                worker_client(-1, 1)

    async def test_tcp_default(self):
        with patch.dict(os.environ, CODE_ANYWHERE_PRIVATE_API="0"):
            async with worker_client(config.RUNTIME_BOT_PORT, 1) as client:
                self.assertIsInstance(client.connector, TCPConnector)
