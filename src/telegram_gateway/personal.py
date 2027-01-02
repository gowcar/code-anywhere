"""Optional first-contact setup for a dedicated private Telegram account."""
import asyncio
import os
from pathlib import Path
import tempfile
import time

from dotenv import dotenv_values

from src import config


def owner():
    if os.getenv("CODE_ANYWHERE_PRIVATE_CHAT") != "1":
        return None
    if not config.CHAT_ID or config.CHAT_ID <= 0 or config.ALLOWED_USERS != {config.CHAT_ID}:
        raise ValueError("Set a single matching private CHAT_ID and ALLOWED_USERS")
    return config.CHAT_ID


async def await_binding():
    if owner() is None or config.GUARDIAN_THREAD_ID:
        return
    while True:
        values = dotenv_values(config.CONFIG_FILE)
        if values.get("GUARDIAN_THREAD_ID") and values.get("CHAT_ID") == str(config.CHAT_ID):
            config.GUARDIAN_THREAD_ID = int(values["GUARDIAN_THREAD_ID"])
            return
        await asyncio.sleep(1)


def save_binding(topic):
    path = Path(config.CONFIG_FILE)
    original = path.read_text()
    if dotenv_values(path).get("CHAT_ID") != str(config.CHAT_ID):
        raise RuntimeError("Private chat has changed; restart the gateway")
    lines = [line for line in original.splitlines() if line.partition("=")[0].strip() != "GUARDIAN_THREAD_ID"]
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        f.write("\n".join(lines + [f"GUARDIAN_THREAD_ID={topic}"]) + "\n")
    os.replace(f.name, path)


class PersonalChat:
    def __init__(self, user_id):
        self.user_id = user_id
        self.created = None
        self.warming_until = 0

    async def accept(self, service, update):
        route = service.router.route(update)
        if route.chat_id != self.user_id or route.user_id != self.user_id:
            return "skip"
        if service.router.guardian_thread_id == -1:
            if route.update_type != "message":
                return "skip"
            if not self.created:
                topic = await service.bot.create_forum_topic(chat_id=self.user_id, name="Guardian")
                self.created = topic.message_thread_id
            save_binding(self.created)
            service.router.guardian_thread_id = self.created
            self.warming_until = time.monotonic() + 180
            if update["message"].get("text", "").split(" ", 1)[0].split("@")[0] == "/start":
                return "skip"
        if time.monotonic() < self.warming_until:
            if not service.dispatcher.worker_sockets[route.target].is_socket():
                return "retry"
        return "dispatch"
