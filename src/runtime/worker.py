"""Run existing PTB handlers as a no-polling worker behind Telegram Gateway."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from telegram import Update
from telegram.ext import Application

from src.ipc import WorkerTarget
from src.ipc.worker_updates import WorkerUpdateServer


class PtbWorker:
    def __init__(
        self,
        application: Application,
        worker: WorkerTarget,
        socket_path: str | Path,
        state_path: str | Path,
    ) -> None:
        self.application = application
        self.endpoint = WorkerUpdateServer(worker, socket_path, state_path, self.process_raw_update)
        self._started = False

    async def start(self) -> None:
        await self.application.initialize()
        try:
            if self.application.post_init:
                await self.application.post_init(self.application)
            await self.application.start()
            await self.endpoint.start()
        except BaseException:
            try:
                await self.endpoint.close()
            finally:
                if self.application.running:
                    await self.application.stop()
                await self.application.shutdown()
            raise
        self._started = True

    async def process_raw_update(self, raw_update: dict[str, Any]) -> None:
        update = Update.de_json(raw_update, self.application.bot)
        await self.application.process_update(update)

    async def close(self) -> None:
        if not self._started:
            return
        try:
            await self.endpoint.close()
        finally:
            try:
                await self.application.stop()
                if self.application.post_shutdown:
                    await self.application.post_shutdown(self.application)
            finally:
                await self.application.shutdown()
                self._started = False
