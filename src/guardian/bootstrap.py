"""One-time creation and durable binding of the Guardian Telegram Thread."""

from __future__ import annotations

import os
from pathlib import Path

from telegram import Bot

from src import config, projects
from src.bot import ensure_quick_keyboard
from src.guardian.workspace import ensure_guardian_workspace
from src.tg_transport import build_request


def _write_env_value(path: Path, key: str, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = path.read_text().splitlines() if path.exists() else []
    replacement = f"{key}={value}"
    output = []
    replaced = False
    for line in lines:
        if line.lstrip().startswith(f"{key}=") or line.lstrip().startswith(f"#{key}="):
            if not replaced:
                output.append(replacement)
                replaced = True
        else:
            output.append(line)
    if not replaced:
        output.append(replacement)
    path.write_text("\n".join(output).rstrip() + "\n")
    os.chmod(path, 0o600)


async def bootstrap_guardian(bot=None) -> int:
    if config.CHAT_ID is None:
        raise RuntimeError("CHAT_ID must be configured before creating Guardian")
    workspace = config.GUARDIAN_WORKSPACE.expanduser().resolve()
    topic_id = config.GUARDIAN_THREAD_ID or projects.get_topic(str(workspace))
    owns_bot = bot is None
    if owns_bot:
        if not config.BOT_TOKEN:
            raise RuntimeError("BOT_TOKEN is required to create Guardian Thread")
        bot = Bot(config.BOT_TOKEN, request=build_request(read_timeout=30, connect_timeout=15))
        await bot.initialize()
    try:
        if topic_id is None:
            topic = await bot.create_forum_topic(chat_id=config.CHAT_ID, name="Guardian")
            topic_id = topic.message_thread_id
        ensure_guardian_workspace(topic_id, workspace)
        _write_env_value(config.CONFIG_FILE, "GUARDIAN_THREAD_ID", str(topic_id))
        config.GUARDIAN_THREAD_ID = topic_id
        await bot.send_message(
            chat_id=config.CHAT_ID,
            message_thread_id=topic_id,
            text=(
                "🛡 Guardian 已建立。它是 Code Anywhere 的独立管理面，默认使用 "
                "Codex + GPT-6-Astra；完成三进程切换与验收后再从这里开始工作。"
            ),
        )
        if config.CHAT_ID > 0:
            await ensure_quick_keyboard(bot, config.CHAT_ID, topic_id)
        return topic_id
    finally:
        if owns_bot:
            await bot.shutdown()
