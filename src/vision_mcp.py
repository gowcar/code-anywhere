"""Stateless local-image reader backed by a fresh Codex/GPT invocation per call."""
import asyncio
import json
import mimetypes
import os
import shutil
from pathlib import Path

from src.stdio_mcp import StdioMCP


mcp = StdioMCP("code-anywhere-vision")
MAX_IMAGE_BYTES = 50 * 1024 * 1024
VISION_PROMPT = (
    "Inspect only the attached image. Describe the visible content accurately and concisely, "
    "including important text, UI state, errors, charts, and spatial relationships when present. "
    "Do not inspect other files and do not use tools. Return only the image analysis."
)


def _validated_image(path: str) -> Path:
    candidate = Path(path).expanduser()
    if not candidate.is_absolute():
        raise ValueError("path 必须是图片的绝对路径")
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise ValueError(f"图片不存在或不可访问：{candidate}") from exc
    if not resolved.is_file():
        raise ValueError(f"不是普通文件：{resolved}")
    media_type, _ = mimetypes.guess_type(resolved.name)
    if not media_type or not media_type.startswith("image/"):
        raise ValueError(f"不是支持的图片文件：{resolved}")
    if resolved.stat().st_size > MAX_IMAGE_BYTES:
        raise ValueError("图片超过 50 MiB")
    return resolved


def _last_answer(stdout: str) -> str:
    answers = []
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        item = event.get("item") or {}
        if event.get("type") == "item.completed" and item.get("type") == "agent_message":
            if text := item.get("text"):
                answers.append(text.strip())
    if not answers:
        raise RuntimeError("GPT 读图没有返回结果")
    return answers[-1]


@mcp.tool()
async def read_image(path: str) -> str:
    """Read one local image with GPT.

Pass exactly one absolute image path. Every call starts a new ephemeral Codex/GPT
session with no resume or prior image history; the subprocess is read-only and its
session is not persisted. Use this when the current model cannot see images itself.
"""
    image = _validated_image(path)
    codex = shutil.which("codex")
    if not codex:
        raise RuntimeError("找不到 codex CLI，无法调用 GPT 读图")
    model = os.getenv("CODE_ANYWHERE_VISION_MODEL", "").strip()
    command = [
        codex, "exec", "--ephemeral", "--ignore-rules", "--skip-git-repo-check",
        "--sandbox", "read-only", "-C", "/tmp", "--image", str(image), "--json",
    ]
    if model:
        command += ["--model", model]
    command.append(VISION_PROMPT)
    process = await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(process.communicate(), timeout=180)
    except asyncio.TimeoutError:
        process.kill()
        await process.communicate()
        raise RuntimeError("GPT 读图超过 180 秒")
    stdout = stdout_bytes.decode(errors="replace")
    stderr = stderr_bytes.decode(errors="replace").strip()
    if process.returncode:
        detail = " ".join(stderr.split())[-500:] or f"exit {process.returncode}"
        raise RuntimeError(f"GPT 读图失败：{detail}")
    return _last_answer(stdout)


if __name__ == "__main__":
    mcp.run()
