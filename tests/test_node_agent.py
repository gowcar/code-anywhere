"""Exercise actual authorization, files, Unix transport and persistent job lifecycle."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from src.node_agent.daemon import NodeDaemon
from src.node_agent.policy import (grant, load_config, sandbox_profile, scoped_path,
                                   signed, verify)
from src.node_agent.proxy import NodeConnection, build_mcp


class NodeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "project"
        self.project.mkdir()
        self.config = self.root / "node.json"
        self.secret = "x" * 48
        self.value = {"enabled": True, "secret": self.secret, "roots": [str(self.project)],
                      "capabilities": ["node.info", "fs.read", "fs.write", "shell.run", "usb.inspect"]}
        self.doc = {"node_id": "test-mac", "projects": {"p": self.value}}
        self.save()
        self.node = NodeDaemon(self.config, self.root / "state")

    def save(self):
        self.config.write_text(json.dumps(self.doc))
        self.config.chmod(0o600)

    async def asyncTearDown(self):
        for t in list(self.node.tasks.values()):
            t.cancel()
        await asyncio.gather(*list(self.node.tasks.values()), return_exceptions=True)
        self.node.db.close()
        self.node.lock.close()
        self.tmp.cleanup()

    async def call(self, method, params=None, project="p"):
        return await self.node.request(signed(project, method, params or {}, self.secret))

    async def test_registration_health_exposes_only_identity_without_project_authority(self):
        self.doc['projects'] = {}
        self.save()
        result = await self.node.request({'id': 'a' * 32, 'method': 'node.health', 'params': {}})
        self.assertEqual(result['node_id'], 'test-mac')
        self.assertNotIn('projects', result)
        self.assertNotIn('secret', json.dumps(result))
        with self.assertRaises(PermissionError):
            await self.node.request({'id': 'a' * 32, 'method': 'fs.read', 'params': {'path': str(self.project)}})
        with self.assertRaises(PermissionError):
            await self.node.request({'id': 'a' * 32, 'method': 'node.health', 'params': {'read': '/private'}})

    async def test_signatures_expiry_and_replay(self):
        message = signed("p", "node.info", {}, self.secret)
        bad = {**message, "params": {"changed": True}}
        with self.assertRaises(PermissionError):
            await self.node.request(bad)
        with self.assertRaises(PermissionError):
            verify(message, self.doc, now=time.time() + 600)
        self.assertEqual((await self.node.request(message))["project_id"], "p")
        with self.assertRaises(PermissionError):
            await self.node.request(message)

    async def test_life_read_is_explicit_project_only_and_revocable(self):
        self.doc.update(project_id="p", execution_mode="trusted_full")
        self.save()
        proxy = NodeConnection(self.config)
        self.assertNotIn("node_life_inspect", build_mcp(proxy).tools)
        with self.assertRaises(PermissionError):
            await proxy.call("life.inspect", {"action": "status"})
        with self.assertRaises(PermissionError):
            await self.call("life.inspect")
        self.value["capabilities"] = ["node.info", "life.inspect"]
        self.save()
        self.assertIn("node_life_inspect", build_mcp(proxy).tools)
        with self.assertRaises(PermissionError):
            await self.call("shell.start", {"command": "pwd"})
        with patch("src.node_agent.daemon.inspect_life", return_value={"rows": []}) as reader:
            self.assertEqual(await self.call("life.inspect", {"action": "status"}), {"rows": []})
            self.assertEqual(reader.await_args.args[0], "p")

        async def revoke(*args):
            self.value["enabled"] = False
            self.save()
            return {"rows": ["private"]}
        with patch("src.node_agent.daemon.inspect_life", side_effect=revoke):
            with self.assertRaises(PermissionError):
                await self.call("life.inspect")

    async def test_disabled_capability_and_configuration_mode(self):
        self.value["capabilities"].remove("fs.write")
        self.save()
        with self.assertRaises(PermissionError):
            await self.call("fs.write", {"path": str(self.project / "a"), "content": "no"})
        self.value["enabled"] = False
        self.save()
        with self.assertRaises(PermissionError):
            await self.call("node.info")
        self.config.chmod(0o644)
        with self.assertRaises(PermissionError):
            load_config(self.config)

    async def test_file_io_and_scope_escape(self):
        path = self.project / "file"
        await self.call("fs.write", {"path": str(path), "content": "hello 世界"})
        self.assertEqual((await self.call("fs.read", {"path": str(path)}))["content"], "hello 世界")
        outside = self.root / "secret"
        outside.write_text("private")
        (self.project / "escape").symlink_to(outside)
        (self.project / "escape-dir").symlink_to(self.root, target_is_directory=True)
        for p in [outside, self.project / "escape", self.project / "escape-dir/secret",
                  self.project / "../secret"]:
            with self.subTest(path=p), self.assertRaises(PermissionError):
                await self.call("fs.read", {"path": str(p)})
        with self.assertRaises(PermissionError):
            await self.call("fs.write", {"path": str(self.project / "escape"), "content": "stolen"})
        self.assertEqual(outside.read_text(), "private")

    async def test_project_memory_lifecycle_uses_existing_file_grants_and_rejects_other_roots(self):
        (self.project/'recon/wiki').mkdir(parents=True)
        base={'root':str(self.project)}
        record=dict(title='先验收用户任务',kind='lesson',trigger='节点管理',action='独立验证完整使用流程。',
                    verification='新增维护移除失败恢复',evidence=['节点验收记录'])
        entry=await self.call('memory.write',{**base,'action':'add','arguments':record})
        self.assertEqual(entry['state'],'candidate')
        self.assertIn('project-memory-v1',(await self.call('node.info'))['features'])
        self.assertEqual(await self.call('memory.read',{**base,'action':'search','arguments':{'query':'节点'}}),[])
        await self.call('memory.write',{**base,'action':'revise','arguments':{'memory_id':entry['id'],
            'version':1,'reason':'独立真实SSH验收通过','state':'active'}})
        rows=await self.call('memory.read',{**base,'action':'search','arguments':{'query':'节点'}})
        self.assertEqual(rows[0]['id'],entry['id'])
        self.assertTrue((self.project/'recon/wiki/MEMORY.json').is_file())
        with self.assertRaises(PermissionError):
            await self.call('memory.read',{**base,'action':'add','arguments':record})
        with self.assertRaises(PermissionError):
            await self.call('memory.read',{'root':str(self.root),'action':'search'})
        self.value['capabilities'].remove('fs.write');self.save()
        with self.assertRaises(PermissionError):
            await self.call('memory.write',{**base,'action':'add','arguments':record})
        self.assertEqual(len(await self.call('memory.read',{**base,'action':'search'})),1)

    async def test_memory_symlink_parent_is_rejected_before_writing(self):
        outside=self.root/'other-project';(outside/'wiki').mkdir(parents=True)
        (self.project/'recon').symlink_to(outside,target_is_directory=True)
        with self.assertRaises((PermissionError,OSError)):
            await self.call('memory.write',{'root':str(self.project),'action':'add','arguments':{}})
        self.assertFalse((outside/'wiki/MEMORY.json').exists())

    async def test_nonregular_files_and_size_limits(self):
        fifo = self.project / "pipe"
        os.mkfifo(fifo)
        with self.assertRaises(ValueError):
            await self.call("fs.read", {"path": str(fifo)})
        with self.assertRaises(ValueError):
            await self.call("fs.write", {"path": str(self.project / "big"), "content": "x" * 524289})

    async def test_cross_project_job_access(self):
        self.doc["projects"]["other"] = dict(self.value)
        self.save()
        self.node.db.execute("INSERT INTO job(id,project,cwd,status) VALUES('j','other',?,'completed')", (str(self.project),))
        self.node.db.commit()
        for method in ["job.status", "job.cancel"]:
            with self.subTest(method=method), self.assertRaises(PermissionError):
                await self.call(method, {"job_id": "j"})

    async def test_shell_has_no_unsandboxed_fallback(self):
        with patch("src.node_agent.daemon.platform.system", return_value="Linux"):
            with self.assertRaises(PermissionError):
                await self.call("shell.start", {"command": "echo no", "cwd": str(self.project)})

    async def test_second_daemon_does_not_change_running_jobs(self):
        self.node.db.execute("INSERT INTO job(id,project,cwd,status) VALUES('active','p',?,'running')", (str(self.project),))
        self.node.db.commit()
        with self.assertRaises(BlockingIOError):
            NodeDaemon(self.config, self.root / "state")
        self.assertEqual(self.node.status("active")["status"], "running")

    async def test_unix_transport_rejects_unsigned_client(self):
        reader = asyncio.StreamReader()
        reader.feed_data(b'{"id":"bad","method":"node.info"}\n')
        reader.feed_eof()

        class Writer:
            data = b""
            def write(self, data): self.data += data
            async def drain(self): pass
            def close(self): pass
            async def wait_closed(self): pass
        writer = Writer()
        await self.node.client(reader, writer)
        self.assertEqual(json.loads(writer.data)["error"], "PermissionError")

    async def test_job_lifecycle_stream_cancel_and_reconnect(self):
        # Exercise real subprocess lifecycle on Linux; OS sandbox enforcement is
        # separately checked on the deployed Mac, not inferred from this harness.
        original = asyncio.create_subprocess_exec

        async def process_harness(*args, **kwargs):
            return await original("/bin/sh", "-c", args[-1], **kwargs)

        with patch("src.node_agent.daemon.platform.system", return_value="Darwin"), \
             patch("src.node_agent.daemon.Path.is_file", return_value=True), \
             patch("src.node_agent.daemon.asyncio.create_subprocess_exec", side_effect=process_harness):
            result = await self.call("shell.start", {"cwd": str(self.project), "command": "printf first; sleep 0.1; printf second >&2"})
            job = result["job_id"]
            await self.node.tasks[job]
            status = await self.call("job.status", {"job_id": job})
            self.assertEqual(status["status"], "completed")
            self.assertEqual(status["exit_code"], 0)
            self.assertEqual({c["stream"] for c in status["chunks"]}, {"stdout", "stderr"})
            self.assertEqual((await self.call("job.status", {"job_id": job, "cursor": status["next_cursor"]}))["chunks"], [])
            # A new MCP request reads the same durable result without replaying work.
            self.assertEqual((await self.call("job.status", {"job_id": job}))["exit_code"], 0)
            result = await self.call("shell.start", {"cwd": str(self.project), "command": "sleep 30"})
            await asyncio.sleep(0.03)
            self.assertEqual((await self.call("job.cancel", {"job_id": result["job_id"]}))["status"], "cancelled")

    async def test_running_job_stops_when_grant_revoked(self):
        original = asyncio.create_subprocess_exec
        async def process_harness(*args, **kwargs):
            return await original("/bin/sh", "-c", args[-1], **kwargs)
        with patch("src.node_agent.daemon.platform.system", return_value="Darwin"), \
             patch("src.node_agent.daemon.Path.is_file", return_value=True), \
             patch("src.node_agent.daemon.asyncio.create_subprocess_exec", side_effect=process_harness):
            result = await self.call("shell.start", {"cwd": str(self.project), "command": "sleep 30"})
            task = self.node.tasks[result["job_id"]]
            self.value["enabled"] = False
            self.save()
            await asyncio.wait_for(task, timeout=3)
            self.assertEqual(self.node.status(result["job_id"])["status"], "failed")

    async def test_proxy_checks_project_before_spawning_ssh(self):
        self.doc["project_id"] = "p"
        self.doc["ssh_command"] = ["false"]
        self.save()
        connection = NodeConnection(self.config)
        with self.assertRaises(PermissionError):
            await connection.call("fs.read", {"path": "/outside"})
        self.assertIsNone(connection.process)
        with self.assertRaises(RuntimeError):
            await connection.call("node.info")
        self.assertIsNone(connection.process)

    async def test_mcp_binds_project_and_exposes_job_controls(self):
        class Connection:
            calls = []
            async def call(self, method, params=None):
                self.calls.append((method, params))
                return {"node_id": "mac"}
        connection = Connection()
        mcp = build_mcp(connection)
        listing = await mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        names = {t["name"] for t in listing["result"]["tools"]}
        self.assertTrue({"node_info", "node_read", "node_write", "node_shell", "node_job", "node_cancel", "node_usb"} <= names)
        for t in listing["result"]["tools"]:
            self.assertNotIn("project_id", t["inputSchema"]["properties"])
        reply = await mcp.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "node_info", "arguments": {}}})
        self.assertFalse(reply["result"]["isError"])

    def test_sandbox_denies_home_reads_and_all_ungranted_writes(self):
        profile = sandbox_profile(["/Users/a/project"], "/private/tmp/node", "/Users/a")
        self.assertIn('(deny file-read* (subpath "/Users/a"))', profile)
        self.assertIn("(deny file-write*)", profile)
        self.assertIn('(subpath "/Users/a/project")', profile)


if __name__ == "__main__":
    unittest.main()
