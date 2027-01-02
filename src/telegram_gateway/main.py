"""Executable entry point for the sole Telegram Bot Token owner."""

from __future__ import annotations

import asyncio
import signal

import httpx
from telegram import Bot

from src import config
from src.ipc import UpdateDeduplicator, WorkerTarget
from src.log import setup_logging
from src.tg_transport import build_request

from .bot_api_proxy import BotApiProxy
from .dispatcher import UpdateDispatcher
from .routing import GatewayRouter
from .service import GatewayService
from src.ipc.unix_rpc import UnixRpcServer


async def run() -> None:
    if not config.BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is required by Telegram Gateway")

    no_keepalive = {"limits": httpx.Limits(max_keepalive_connections=0, max_connections=10)}
    updates_request = build_request(
        read_timeout=60,
        connect_timeout=15,
        pool_timeout=10,
        httpx_kwargs=no_keepalive,
    )
    default_request = build_request(
        read_timeout=30,
        connect_timeout=15,
        pool_timeout=10,
        httpx_kwargs=no_keepalive,
    )
    bot = Bot(
        config.BOT_TOKEN,
        request=default_request,
        get_updates_request=updates_request,
    )
    proxy = BotApiProxy(config.BOT_TOKEN, default_request)
    proxy_server = UnixRpcServer(config.GATEWAY_BOT_API_SOCKET, proxy.handle)
    router = GatewayRouter(config.GUARDIAN_THREAD_ID or -1)
    dedupe = UpdateDeduplicator(config.GATEWAY_DEDUPE_FILE)
    dispatcher = UpdateDispatcher(
        router,
        dedupe,
        {
            WorkerTarget.GUARDIAN: config.GUARDIAN_WORKER_SOCKET,
            WorkerTarget.RUNTIME: config.RUNTIME_WORKER_SOCKET,
        },
    )
    service = GatewayService(bot, dispatcher, proxy_server)
    from .personal import PersonalChat, owner
    if account := owner():
        service.personal = PersonalChat(account)
    await service.start()
    poll_task = asyncio.create_task(service.poll_forever(), name="ca:telegram-gateway")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass
    try:
        done, _ = await asyncio.wait(
            [poll_task, asyncio.create_task(stop.wait())],
            return_when=asyncio.FIRST_COMPLETED,
        )
        if poll_task in done:
            poll_task.result()
    finally:
        poll_task.cancel()
        try:
            await poll_task
        except asyncio.CancelledError:
            pass
        await service.close()
        dedupe.close()


def main() -> None:
    setup_logging()
    asyncio.run(run())


if __name__ == "__main__":
    main()
