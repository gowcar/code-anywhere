import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from src.node_agent import diagnostic_filter, diagnostics, project_access
from src.node_agent.registry import private_json


class DiagnosticGrantTests(unittest.IsolatedAsyncioTestCase):
    async def test_grant_follows_rotation_and_relaunch_but_rejects_other_callers(self):
        with tempfile.TemporaryDirectory() as root:
            workspace = str(Path(root).resolve())
            path = Path(root) / "grants.json"
            record = {"workspace": workspace, "topic_id": 17, "node_id": "work-mac",
                      "directory": "/Users/example/Library/Logs/SeaTalk Buddy", "profile": "seatalk-desktop"}
            private_json(path, {"version": 1, "grants": [record]})
            active = {"cwd": workspace, "topic_id": 17, "tmux_pane": "%7", "backend": "codex", "session_id": "old"}
            with patch.object(diagnostics, "GRANTS_FILE", path), \
                 patch.object(project_access.procinfo, "cwd", return_value=workspace), \
                 patch.object(project_access.procinfo, "start_token", return_value="before") as start, \
                 patch.object(project_access, "caller_processes", return_value=[("101", "before")]) as caller, \
                 patch.object(project_access, "_http", AsyncMock(return_value={"sessions": [active]})), \
                 patch.object(project_access.backends, "pane_processes", AsyncMock(return_value=["101"])) as pane, \
                 patch.object(project_access.backends, "codex_transcript", AsyncMock(return_value=("old", "/old"))) as native:
                grant, session = await project_access.caller_grant(diagnostics._grant_for)
                self.assertEqual((grant.topic_id, session), (17, "old"))
                native.return_value = ("new", "/new")
                with self.assertRaises(PermissionError):
                    await project_access.caller_grant(diagnostics._grant_for)  # stale watcher is not enough
                active["session_id"] = "new"
                self.assertEqual(await project_access.caller_grant(diagnostics._grant_for), (grant, "new"))
                active.update(tmux_pane="%8", session_id="resumed")
                native.return_value = ("resumed", "/resumed")
                caller.return_value = [("102", "after")]
                start.return_value, pane.return_value = "after", ["102"]
                self.assertEqual(await project_access.caller_grant(diagnostics._grant_for), (grant, "resumed"))
                pane.return_value = ["88"]
                with self.assertRaises(PermissionError):
                    await project_access.caller_grant(diagnostics._grant_for)
                pane.return_value, active["topic_id"] = ["102"], 18
                with self.assertRaises(PermissionError):
                    await project_access.caller_grant(diagnostics._grant_for)

    async def test_missing_grant_does_not_contact_runtime_or_node(self):
        with tempfile.TemporaryDirectory() as root, \
             patch.object(diagnostics, "GRANTS_FILE", Path(root) / "missing.json"), \
             patch.object(project_access, "caller_processes", return_value=[("123", "before")]), \
             patch.object(project_access.procinfo, "cwd", return_value=root), \
             patch.object(project_access, "_http", AsyncMock()) as http, \
             patch.object(diagnostics, "_read_node", AsyncMock()) as node:
            with self.assertRaises(PermissionError):
                await diagnostics.read_project_logs()
            http.assert_not_awaited()
            node.assert_not_awaited()


class FilterTests(unittest.TestCase):
    def test_only_fixed_logs_and_diagnostic_fields_are_returned(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            at = "2026-12-28T09:36:00Z"
            source = {"at": at, "path": "/request", "status": 422, "command": 513,
                      "message": "private-body", "source": "private-source", "recipient": "private-id"}
            (base / "connection.jsonl").write_text(json.dumps(source) + "\n")
            (base / "renderer-diagnostics.jsonl.1").write_text(json.dumps({**source, "path": "/private-url"}) + "\n")
            (base / "chat.jsonl").write_text(json.dumps(source) + "\n")
            self.assertEqual(diagnostic_filter.read_logs(base)["events"], [])
            start, end = map(diagnostic_filter.parse_time, ("2026-12-28T17:33:00+08:00", "2026-12-28T17:44:00+08:00"))
            result = diagnostic_filter.read_logs(base, start, end)
            self.assertEqual(len(result["files"]), 2)
            self.assertEqual([e.get("path") for e in result["events"]], ["/request", None])
            self.assertNotIn("private-", json.dumps(result))
