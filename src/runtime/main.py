"""Executable compatibility Runtime Worker using the existing PTB handlers."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import signal

from src import config
from src.api_server import set_bot, start_api_server, stop_watchers
from src.bot import create_app
from src.ipc import GatewayRequest, WorkerTarget
from src.log import setup_logging

from .worker import PtbWorker


async def run() -> None:
    from src.telegram_gateway.personal import await_binding
    await await_binding()
    request = GatewayRequest(config.GATEWAY_BOT_API_SOCKET)
    updates_request = GatewayRequest(config.GATEWAY_BOT_API_SOCKET)
    app = create_app(
        token="0:CODE_ANYWHERE_WORKER",
        request=request,
        get_updates_request=updates_request,
    )

    opencode = None
    session_hub = None
    if os.getenv("CODE_ANYWHERE_OPENCODE_URL"):
        from src.opencode.bridge import Bridge
        from src.opencode.client import OpenCodeClient
        from src.opencode.store import Store

        password = Path(os.environ["CODE_ANYWHERE_OPENCODE_PASSWORD_FILE"]).read_text().strip()
        client = OpenCodeClient(os.environ["CODE_ANYWHERE_OPENCODE_URL"], password)
        if thread_config := os.getenv('CODE_ANYWHERE_OPENCODE_THREADS_CONFIG'):
            from src.opencode.thread_client import ThreadClient
            client = ThreadClient.configured(client.url, password, json.loads(Path(thread_config).read_text()), run=True)
        opencode = Bridge(
            app.bot,
            client,
            Store(Path(os.environ["CODE_ANYWHERE_OPENCODE_STATE"])),
            config.ALLOWED_USERS,
            public_url=os.getenv("CODE_ANYWHERE_OPENCODE_PUBLIC_URL", ""),
            internal_url=os.getenv("CODE_ANYWHERE_OPENCODE_INTERNAL_URL", ""),
            chat_id=config.CHAT_ID,
        )
        opencode.install(app)
        if thread_config:
            from src import agent_sessions
            from src.session_hub import SessionHub
            session_hub = SessionHub(client,config.PROCESS_STATE_DIR/'collaboration.sqlite3',
                key_file=config.PROCESS_STATE_DIR/'native-adapter.key', bindings=opencode.store)
            agent_sessions.hub = session_hub

    original_post_init = app.post_init

    async def combined_post_init(application):
        if original_post_init:
            await original_post_init(application)
        set_bot(application.bot, application)
        await start_api_server()

    app.post_init = combined_post_init
    worker = PtbWorker(
        app,
        WorkerTarget.RUNTIME,
        config.RUNTIME_WORKER_SOCKET,
        config.RUNTIME_DEDUPE_FILE,
    )
    await worker.start()
    if opencode:
        await opencode.start()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass
    try:
        await stop.wait()
    finally:
        if opencode:
            await opencode.close()
        if session_hub:
            from src import agent_sessions
            agent_sessions.hub = None
            await session_hub.browser.close()
            session_hub.close()
        await stop_watchers()
        await worker.close()


def main() -> None:
    if config.BOT_TOKEN:
        raise RuntimeError(
            "Runtime Worker must start with CODE_ANYWHERE_NO_BOT_TOKEN=1"
        )
    setup_logging()
    asyncio.run(run())


if __name__ == "__main__":
    main()
