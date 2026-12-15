import json
from pathlib import Path
import tempfile
import unittest

from src.node_agent.manage import attach, config_path, inventory


class MultiNodeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def config(self, name, node):
        path = self.root / name
        path.write_text(json.dumps({"node_id": node, "project_id": "watch-project",
                                    "local_release": "/private/node-release", "ssh_command": ["ssh", node],
                                    "projects": {"watch-project": {"secret": "x" * 48, "enabled": True,
                                                                   "roots": ["/Users/a/watch"], "capabilities": ["node.info"]}}}))
        path.chmod(0o600)
        return path

    def test_another_node_does_not_replace_legacy_project_grant(self):
        first = self.config("watch-project.json", "work-mac")
        self.assertEqual(config_path(self.root, "watch-project", "work-mac"), first)
        self.assertEqual(config_path(self.root, "watch-project", "build-mac"),
                         self.root / "watch-project--build-mac.json")

    def test_one_project_attaches_two_independent_named_nodes(self):
        first = self.config("watch-project.json", "work-mac")
        second = self.config("watch-project--build-mac.json", "build-mac")
        project = self.root / "project"
        project.mkdir()
        (project / "opencode.json").write_text(json.dumps({"model": "yard/example", "mcp": {"servers": {"existing": {"type": "local", "command": ["example"]}}}}))
        one, two = attach(project, first), attach(project, second)
        data = json.loads((project / "opencode.json").read_text())
        self.assertNotEqual(one["mcp_name"], two["mcp_name"])
        self.assertEqual(set(data["mcp"]["servers"]), {"existing", "node_work_mac", "node_build_mac"})
        self.assertEqual(data["model"], "yard/example")
        self.assertEqual(attach(project, first)["mcp_name"], one["mcp_name"])
        self.assertEqual(len(inventory(self.root, "watch-project")), 2)
        self.assertNotIn("secret", json.dumps(inventory(self.root, "watch-project")))

