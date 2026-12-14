import json
import asyncio
import tempfile
import unittest
from pathlib import Path

from telegram import InputFile
from telegram.request import BaseRequest, RequestData
from telegram.request._requestparameter import RequestParameter

from src.ipc import GatewayRequest, RpcResponse, UnixRpcServer
from src.telegram_gateway.bot_api_proxy import BotApiProxy


class FakeTelegramRequest(BaseRequest):
    def __init__(self):
        self.calls = []
        self.initialized = False

    @property
    def read_timeout(self):
        return 5.0

    async def initialize(self):
        self.initialized = True

    async def shutdown(self):
        self.initialized = False

    async def do_request(self, url, method, request_data=None, **_kwargs):
        files = {}
        if request_data:
            for name, (filename, content, mimetype) in request_data.multipart_data.items():
                files[name] = (filename, content.read(), mimetype)
        self.calls.append((url, method, request_data.json_parameters if request_data else {}, files))
        if method == "GET":
            return 200, b"downloaded\x00file"
        return 200, json.dumps({"ok": True, "result": True}).encode()


class GatewayRequestTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.socket = Path(self.temp.name) / "gateway.sock"
        self.telegram = FakeTelegramRequest()
        self.proxy = BotApiProxy("REAL:TOKEN", self.telegram)
        await self.proxy.initialize()
        self.server = UnixRpcServer(self.socket, self.proxy.handle)
        await self.server.start()
        self.request = GatewayRequest(self.socket)
        await self.request.initialize()

    async def asyncTearDown(self):
        await self.request.shutdown()
        await self.server.close()
        await self.proxy.shutdown()
        self.temp.cleanup()

    async def test_plain_bot_api_request_uses_real_gateway_token(self):
        data = RequestData([RequestParameter.from_input("chat_id", 42),
                            RequestParameter.from_input("text", "hello")])
        status, payload = await self.request.do_request(
            "https://api.telegram.org/botWORKER:PLACEHOLDER/sendMessage", "POST", data
        )
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(payload)["ok"])
        url, method, parameters, files = self.telegram.calls[-1]
        self.assertEqual(url, "https://api.telegram.org/botREAL:TOKEN/sendMessage")
        self.assertNotIn("WORKER", url)
        self.assertEqual((method, parameters, files),
                         ("POST", {"chat_id": "42", "text": "hello"}, {}))

    async def test_final_message_waits_for_inflight_draft_in_its_thread_only(self):
        entered, release = asyncio.Event(), asyncio.Event()
        calls = []
        original = self.telegram.do_request

        async def transport(url, method, request_data=None, **kwargs):
            if url.endswith("sendMessageDraft"):
                entered.set()
                await release.wait()
            calls.append((url.rsplit("/", 1)[-1], request_data.json_parameters["message_thread_id"]))
            return await original(url, method, request_data, **kwargs)

        self.telegram.do_request = transport

        async def send(method, thread):
            data = RequestData([RequestParameter.from_input("chat_id", 42),
                                RequestParameter.from_input("message_thread_id", thread)])
            return await self.request.do_request(f"https://api.telegram.org/botWORKER/{method}", "POST", data)

        draft = asyncio.create_task(send("sendMessageDraft", 7))
        await entered.wait()
        final = asyncio.create_task(send("sendMessage", 7))
        other = asyncio.create_task(send("sendMessage", 8))
        await asyncio.wait_for(other, 2)
        self.assertFalse(final.done())
        release.set()
        await asyncio.gather(draft, final)
        self.assertEqual(calls[-2:], [("sendMessageDraft", "7"), ("sendMessage", "7")])

    async def test_multipart_bytes_cross_socket_without_json_encoding(self):
        content = b"line one\nline two\x00binary"
        data = RequestData([
            RequestParameter.from_input("chat_id", 42),
            RequestParameter.from_input("document", InputFile(content, filename="a.bin")),
        ])
        status, _ = await self.request.do_request(
            "https://api.telegram.org/botWORKER:PLACEHOLDER/sendDocument", "POST", data
        )
        self.assertEqual(status, 200)
        _, _, _, files = self.telegram.calls[-1]
        self.assertEqual(files["document"], ("a.bin", content, "application/octet-stream"))

    async def test_file_download_is_proxied_without_worker_token(self):
        status, payload = await self.request.do_request(
            "https://api.telegram.org/file/botWORKER:PLACEHOLDER/documents/report%20one.pdf",
            "GET",
        )
        self.assertEqual((status, payload), (200, b"downloaded\x00file"))
        url, method, parameters, files = self.telegram.calls[-1]
        self.assertEqual(
            url,
            "https://api.telegram.org/file/botREAL:TOKEN/documents/report%20one.pdf",
        )
        self.assertEqual((method, parameters, files), ("GET", {}, {}))

    async def test_server_rejects_non_socket_collision(self):
        collision = Path(self.temp.name) / "regular-file"
        collision.write_text("keep")
        server = UnixRpcServer(collision, lambda *_: RpcResponse(200, b"ok"))
        with self.assertRaisesRegex(Exception, "refusing to replace"):
            await server.start()
        self.assertEqual(collision.read_text(), "keep")

    async def test_server_does_not_unlink_active_socket(self):
        competing = UnixRpcServer(self.socket, self.proxy.handle)
        with self.assertRaisesRegex(Exception, "already active"):
            await competing.start()
        self.assertTrue(self.socket.exists())

    async def test_worker_cannot_take_over_gateway_polling(self):
        data = RequestData([])
        status, payload = await self.request.do_request(
            "https://api.telegram.org/botWORKER:PLACEHOLDER/getUpdates", "POST", data
        )
        self.assertEqual(status, 500)
        self.assertIn("reserved for Telegram Gateway", json.loads(payload)["description"])
        self.assertEqual(self.telegram.calls, [])


if __name__ == "__main__":
    unittest.main()
