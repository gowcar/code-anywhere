import asyncio
import json
from pathlib import Path
import tempfile
import unittest

from aiohttp import web

from src.opencode.client import OpenCodeClient, OpenCodeError
from src.opencode.store import Store, input_id


class ClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.auth = []
        self.inputs = {}

        async def prompt(request):
            self.auth.append(request.headers.get("Authorization"))
            body = await request.json()
            self.inputs.setdefault(body["id"], body)
            return web.json_response({"data": self.inputs[body["id"]]})

        async def events(request):
            response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await response.prepare(request)
            if getattr(self, "large_event", False):
                await response.write(("data: " + json.dumps({"type": "session.text.delta", "data": {"delta": "x" * 200_000}}) + "\n\n").encode())
                return response
            wire = ': heartbeat\r\ndata: {"type":"session.text.delta",\r\ndata: "data":{"delta":"你好"}}\r\n\r\n'.encode()
            # Split inside multi-byte characters and CRLF terminators.
            for byte in wire:
                await response.write(bytes([byte]))
            await response.write(b'data: {"type":"incomplete"}')
            return response

        async def messages(request):
            cursor = request.query.get("cursor")
            return web.json_response({"data": [{"id": "second" if cursor else "first"}],
                                      "cursor": {"next": None if cursor else "page2"}})

        async def error(request):
            return web.json_response({"message": "secret-api-key", "_tag": "BadKey"}, status=401)

        async def create(request):
            self.created = await request.json()
            return web.json_response({'data': self.created})

        app = web.Application()
        app.router.add_post("/api/session/ses_test/prompt", prompt)
        app.router.add_post('/api/session', create)
        app.router.add_get("/api/session/ses_test/message", messages)
        app.router.add_get("/api/event", events)
        app.router.add_get("/api/info", error)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        self.site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await self.site.start()
        port = self.site._server.sockets[0].getsockname()[1]
        self.client = await OpenCodeClient(f"http://127.0.0.1:{port}", "password").__aenter__()

    async def asyncTearDown(self):
        await self.client.__aexit__()
        await self.runner.cleanup()

    async def test_sse_fragmented_utf8_multiline_heartbeat_and_truncation(self):
        async with self.client.events() as stream:
            events = [event async for event in stream]
        self.assertEqual(events, [{"type": "session.text.delta", "data": {"delta": "你好"}}])

    async def test_retries_share_one_upstream_message_and_auth_is_sent(self):
        message_id = input_id(42, 7, 100)
        await self.client.prompt("ses_test", "hello", message_id)
        await self.client.prompt("ses_test", "hello", message_id)
        self.assertEqual(len(self.inputs), 1)
        self.assertEqual(self.auth, ["Basic b3BlbmNvZGU6cGFzc3dvcmQ="] * 2)

    async def test_history_follows_pagination(self):
        messages = [m async for m in self.client.messages("ses_test")]
        self.assertEqual([m["id"] for m in messages], ["first", "second"])

    async def test_untitled_creation_preserves_native_automatic_naming_and_explicit_titles(self):
        await self.client.create_session('ses_new', '/project')
        self.assertNotIn('title', self.created)
        await self.client.create_session('ses_named', '/project', 'User title')
        self.assertEqual(self.created['title'], 'User title')

    async def test_errors_do_not_disclose_provider_response(self):
        with self.assertRaises(OpenCodeError) as caught:
            await self.client.info()
        self.assertEqual(caught.exception.status, 401)
        self.assertNotIn("secret", str(caught.exception))

    async def test_sse_accepts_events_larger_than_default_http_line_buffer(self):
        self.large_event = True
        async with self.client.events() as stream:
            events = [event async for event in stream]
        self.assertEqual(len(events[0]["data"]["delta"]), 200_000)


class StoreTests(unittest.TestCase):
    def test_restart_preserves_binding_input_outbox_and_delivery_receipts(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "control.sqlite3"
            store = Store(path)
            store.bind(42, 7, "ses_test", directory)
            key = input_id(42, 7, 100)
            store.enqueue(key, "ses_test", {"text": "hello"})
            store.enqueue(key, "ses_test", {"text": "duplicate"})
            store.add_album_message("42:7:group", {"message_id": 100, "caption": "photo"})
            store.mark("ses_test:answer:0", 12)
            store.close()
            store = Store(path)
            self.assertEqual(store.get(42, 7)["session_id"], "ses_test")
            self.assertEqual(len(store.pending()), 1)
            self.assertEqual(json.loads(store.pending()[0]["payload"])["text"], "hello")
            self.assertTrue(store.sent("ses_test:answer:0"))
            self.assertTrue(store.is_own_input(key))
            self.assertEqual(store.albums(), {"42:7:group": [{"message_id": 100, "caption": "photo"}]})
            store.remove_album("42:7:group")
            self.assertEqual(store.albums(), {})
            store.accept(key)
            self.assertEqual(store.pending(), [])
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            store.close()

    def test_input_identity_includes_chat_and_topic(self):
        self.assertNotEqual(input_id(42, 7, 1), input_id(43, 7, 1))
        self.assertNotEqual(input_id(42, 7, 1), input_id(42, 8, 1))
