import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from src.node_agent import project_access, project_execution
from src.node_agent.registry import private_json


class ProjectNodeExecutionTests(unittest.IsolatedAsyncioTestCase):
    async def test_same_topic_can_start_then_poll_after_rotation(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            workspace = str(root / "workspace")
            grants = root / "execution.json"
            record = dict(workspace=workspace, topic_id=17, node_id="work-mac", project_id="mac-existing")
            private_json(grants, {"version": 1, "grants": [record]})
            active = dict(cwd=workspace, topic_id=17, tmux_pane="%7", backend="codex", session_id="old")
            job_id = "1" * 32
            with patch.object(project_execution, "GRANTS_FILE", grants), \
                 patch.object(project_execution, "JOBS_DIR", root / "jobs"), \
                 patch.object(project_access, "caller_processes", return_value=[("101", "before")]) as caller, \
                 patch.object(project_access.procinfo, "cwd", return_value=workspace) as cwd, \
                 patch.object(project_access.procinfo, "start_token", return_value="before") as start, \
                 patch.object(project_access, "_http", AsyncMock(return_value={"sessions": [active]})), \
                 patch.object(project_access.backends, "pane_processes", AsyncMock(return_value=["101"])) as pane, \
                 patch.object(project_access.backends, "codex_transcript", AsyncMock(return_value=("old", "/old"))) as native, \
                 patch.object(project_execution, "AccountNodes") as account:
                nodes = account.return_value
                value = {"enabled": True, "secret": "x" * 32, "roots": ["/tmp"], "capabilities": ["shell.run"]}
                nodes.configuration.return_value = (None, {"projects": {"mac-existing": value}})
                nodes.call = AsyncMock(side_effect=[{"job_id": job_id}, {"status": "completed", "exit_code": 0}])

                result = await project_execution.start("pwd", "/tmp", 15)
                self.assertEqual(result["job_id"], job_id)
                nodes.call.assert_awaited_once_with(
                    "work-mac", "shell.start", {"command": "pwd", "cwd": "/tmp", "timeout": 15},
                    project_id="mac-existing",
                )
                self.assertEqual(json.loads((root / "jobs" / (job_id + ".json")).read_text()), record)

                native.return_value = ("new", "/new")
                with self.assertRaisesRegex(PermissionError, "current Codex"):
                    await project_execution.status(job_id, 0)
                active.update(tmux_pane="%8", session_id="new")
                caller.return_value, pane.return_value, start.return_value = [("102", "after")], ["102"], "after"
                completed = await project_execution.status(job_id, 7)
                self.assertEqual(completed["exit_code"], 0)
                nodes.call.assert_awaited_with(
                    "work-mac", "job.status", {"job_id": job_id, "cursor": 7}, project_id="mac-existing",
                )

                with self.assertRaisesRegex(PermissionError, "No job receipt"):
                    await project_execution.status("2" * 32, 0)
                with self.assertRaisesRegex(ValueError, "Invalid node job ID"):
                    await project_execution.status("../jobs/" + job_id, 0)
                value["capabilities"] = ["node.info"]
                with self.assertRaisesRegex(PermissionError, "shell.run"):
                    await project_execution.status(job_id, 0)
                value["capabilities"].append("shell.run")
                active["topic_id"] = 18
                with self.assertRaisesRegex(PermissionError, "current Codex"):
                    await project_execution.start("pwd", "/tmp", 15)
                cwd.return_value = str(root / "unrelated")
                with self.assertRaisesRegex(PermissionError, "node execution grant"):
                    await project_execution.start("pwd", "/tmp", 15)
                self.assertEqual(nodes.call.await_count, 2)
