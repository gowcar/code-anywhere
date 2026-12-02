import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import vision_mcp


class FakeProcess:
    def __init__(self, answer="看到了图片", returncode=0, stderr=b""):
        event = {"type": "item.completed", "item": {"type": "agent_message", "text": answer}}
        self.stdout = (json.dumps(event) + "\n").encode()
        self.stderr = stderr
        self.returncode = returncode
        self.killed = False

    async def communicate(self):
        return self.stdout, self.stderr

    def kill(self):
        self.killed = True


class VisionMCPTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.image = Path(self.temp.name, "sample.png")
        self.image.write_bytes(b"\x89PNG\r\n\x1a\n")

    def tearDown(self):
        self.temp.cleanup()

    def test_tool_schema_accepts_only_one_path(self):
        spec = vision_mcp.mcp.tools["read_image"]["spec"]
        self.assertEqual(spec["inputSchema"]["required"], ["path"])
        self.assertEqual(list(spec["inputSchema"]["properties"]), ["path"])
        self.assertIn("new ephemeral", spec["description"])

    def test_rejects_relative_or_non_image_paths(self):
        with self.assertRaisesRegex(ValueError, "绝对路径"):
            vision_mcp._validated_image("sample.png")
        text = Path(self.temp.name, "sample.txt")
        text.write_text("x")
        with self.assertRaisesRegex(ValueError, "图片文件"):
            vision_mcp._validated_image(str(text))

    async def test_each_call_starts_fresh_ephemeral_read_only_codex(self):
        commands = []

        async def create(*args, **kwargs):
            commands.append((args, kwargs))
            return FakeProcess()

        with patch.object(vision_mcp.shutil, "which", return_value="/bin/codex"), \
             patch.object(vision_mcp.asyncio, "create_subprocess_exec", side_effect=create):
            self.assertEqual(await vision_mcp.read_image(str(self.image)), "看到了图片")
            self.assertEqual(await vision_mcp.read_image(str(self.image)), "看到了图片")

        self.assertEqual(len(commands), 2)
        for args, kwargs in commands:
            self.assertIn("--ephemeral", args)
            self.assertIn("--ignore-rules", args)
            self.assertIn("read-only", args)
            self.assertIn(str(self.image), args)
            self.assertNotIn("resume", args)
            self.assertEqual(kwargs["stdin"], asyncio.subprocess.DEVNULL)

    async def test_surfaces_codex_failure(self):
        async def create(*args, **kwargs):
            return FakeProcess(returncode=1, stderr=b"gateway unavailable")

        with patch.object(vision_mcp.shutil, "which", return_value="/bin/codex"), \
             patch.object(vision_mcp.asyncio, "create_subprocess_exec", side_effect=create):
            with self.assertRaisesRegex(RuntimeError, "gateway unavailable"):
                await vision_mcp.read_image(str(self.image))


if __name__ == "__main__":
    unittest.main()
