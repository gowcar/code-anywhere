"""Executable Guardian Worker entry point."""

from __future__ import annotations

import asyncio
from pathlib import Path
import signal

from src import config
from src.api_server import set_bot, start_api_server, stop_watchers
from src.bot import create_app
from src.ipc import GatewayRequest, WorkerTarget
from src.log import setup_logging
from src.runtime import PtbWorker

from .workspace import ensure_guardian_workspace
from .project_wizard import ProjectWizard


async def run() -> None:
    from src.telegram_gateway.personal import await_binding
    await await_binding()
    if config.GUARDIAN_THREAD_ID is None:
        raise RuntimeError("GUARDIAN_THREAD_ID is required by Guardian Worker")
    ensure_guardian_workspace()
    request = GatewayRequest(config.GATEWAY_BOT_API_SOCKET)
    updates_request = GatewayRequest(config.GATEWAY_BOT_API_SOCKET)
    app = create_app(
        token="0:CODE_ANYWHERE_GUARDIAN",
        request=request,
        get_updates_request=updates_request,
        role="guardian",
    )
    ProjectWizard(
        Path.home() / '.config/code-anywhere/projects.json',
        config.PROCESS_STATE_DIR / 'project-wizards.sqlite3',
        allowed_users=config.ALLOWED_USERS, guardian_topic=config.GUARDIAN_THREAD_ID,
    ).install(app)

    original_post_init = app.post_init

    async def combined_post_init(application):
        if original_post_init:
            await original_post_init(application)
        set_bot(application.bot, application)
        await start_api_server()

    app.post_init = combined_post_init
    worker = PtbWorker(
        app,
        WorkerTarget.GUARDIAN,
        config.GUARDIAN_WORKER_SOCKET,
        config.GUARDIAN_DEDUPE_FILE,
    )
    await worker.start()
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
        await stop_watchers()
        await worker.close()


def main() -> None:
    if config.BOT_TOKEN:
        raise RuntimeError(
            "Guardian Worker must start with CODE_ANYWHERE_NO_BOT_TOKEN=1"
        )
    setup_logging()
    asyncio.run(run())


if __name__ == "__main__":
    main()
