"""recon project-root resolution and SessionStart context tests."""

import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src import recon
from src.project_memory import MemoryStore


class ReconRootTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "project"
        self.child = self.root / "services" / "server"
        self.child.mkdir(parents=True)

    def test_existing_recon_is_found_from_repository_subdirectory(self):
        progress = self.root / "recon" / "PROGRESS.md"
        progress.parent.mkdir()
        progress.write_text(
            "# PROGRESS\n\n## 📍 当前位置\n根项目的真实进度。\n\n## 🎯 目标\n完成。\n",
            encoding="utf-8",
        )

        created = recon.ensure_skeleton(str(self.child))
        context = recon.build_session_context(str(self.child))

        self.assertFalse(created)
        self.assertEqual(recon.resolve_project_root(str(self.child)), self.root.resolve())
        self.assertFalse((self.child / "recon").exists())
        self.assertFalse((self.child / "CLAUDE.md").exists())
        self.assertTrue((self.root / "CLAUDE.md").exists())
        self.assertIn("根项目的真实进度。", context or "")
        self.assertNotIn("空白模板", context or "")

    def test_git_root_is_used_when_recon_does_not_exist_yet(self):
        subprocess.run(
            ["git", "init", "-q", str(self.root)],
            check=True,
            capture_output=True,
            text=True,
        )

        created = recon.ensure_skeleton(str(self.child))

        self.assertTrue(created)
        self.assertEqual(recon.resolve_project_root(str(self.child)), self.root.resolve())
        self.assertTrue((self.root / "recon" / "PROGRESS.md").exists())
        self.assertTrue((self.root / "CLAUDE.md").exists())
        self.assertFalse((self.child / "recon").exists())
        self.assertFalse((self.child / "CLAUDE.md").exists())

    def test_recon_in_home_is_not_inherited_by_projects_below_it(self):
        home = Path(self.tmp.name)
        progress = home / "recon" / "PROGRESS.md"
        progress.parent.mkdir()
        progress.write_text("# PROGRESS\n\n## 📍 当前位置\nhome 项目的进度。\n", encoding="utf-8")

        with mock.patch.object(recon, "_home_dirs", return_value={home.resolve()}):
            created = recon.ensure_skeleton(str(self.child))
            context = recon.build_session_context(str(self.child))
            home_root = recon.resolve_project_root(str(home))

        self.assertTrue(created)
        self.assertTrue((self.child / "recon" / "PROGRESS.md").exists())
        self.assertNotIn("home 项目的进度。", context or "")
        self.assertEqual(home_root, home.resolve())

    def test_large_progress_keeps_memory_recall_and_actual_utf8_budget(self):
        recon.ensure_skeleton(str(self.root))
        (self.root/'recon/PROGRESS.md').write_text('## 📍 当前位置\n'+'节点管理。'*500)
        store = MemoryStore(self.root)
        entry = store.add(title='用户交付约束', kind='constraint', trigger='交付', action='必须区分已上线与待真人验证。',
            verification='验收记录', evidence=['用户2026-12-17要求'], state='active')
        ctx = recon.build_session_context(str(self.child))
        self.assertIn('必须区分已上线', ctx)
        self.assertIn(entry['id'], ctx)
        self.assertLessEqual(len(ctx.encode()), recon.SESSION_CTX_MAX_BYTES)
        store.revise(entry['id'], version=1, reason='用户取消', state='retired')
        self.assertNotIn(entry['id'], recon.build_session_context(str(self.child)))

    def test_last_current_position_section_is_extracted_and_corrupt_memory_does_not_block_startup(self):
        recon.ensure_skeleton(str(self.root))
        (self.root/'recon/PROGRESS.md').write_text('# PROGRESS\n\n## 📍 当前位置\n完成节点改造。\n')
        path=self.root/'recon/wiki/MEMORY.json'
        path.write_text('{not valid')
        ctx=recon.build_session_context(str(self.root))
        self.assertIn('完成节点改造', ctx)
        self.assertIn('项目记忆暂不可读', ctx)

    def test_byte_threshold_catches_one_long_line_and_exact_boundaries(self):
        self.assertEqual(recon._file_health("x" * 8191, progress=True)["status"], "ok")
        self.assertEqual(recon._file_health("x" * 8192, progress=True)["status"], "review")
        health = recon._file_health("节" * 6000, progress=True)
        self.assertEqual(health, {"lines": 1, "bytes": 18000, "status": "priority"})
        self.assertEqual(recon._file_health("x\n" * 120, progress=True)["status"], "review")
        self.assertEqual(recon._file_health("x\n" * 250, progress=True)["status"], "priority")

    def test_warning_survives_large_context_with_memory_and_curated_index(self):
        recon.ensure_skeleton(str(self.root))
        (self.root / "recon/PROGRESS.md").write_text("## 📍 当前位置\n" + "当前任务\n" * 300)
        wiki = self.root / "recon/wiki"
        (wiki / "README.md").write_text("# 索引\n[主文档](topic.md)\n")
        (wiki / "topic.md").write_text("# 主题\n")
        store = MemoryStore(self.root)
        entry = store.add(title="验收", kind="constraint", trigger="任务", action="保留待验证事项。",
                          verification="验收", evidence=["用户决定"], state="active")
        ctx = recon.build_session_context(str(self.root))
        self.assertIn("优先收敛", ctx)
        self.assertLess(ctx.index("优先收敛"), ctx.index("📍 当前位置"))
        self.assertIn(entry["id"], ctx)
        self.assertIn("README.md", ctx)
        self.assertIn("当前任务", ctx)
        self.assertLessEqual(len(ctx.encode()), recon.SESSION_CTX_MAX_BYTES)

    def test_audit_is_read_only_and_skips_private_backups_and_external_links(self):
        recon.ensure_skeleton(str(self.root))
        base = self.root / "recon"
        outside = Path(self.tmp.name) / "external.md"
        outside.write_text("私有正文" * 10000)
        (base / "wiki/external.md").symlink_to(outside)
        (base / "decisions/2026-12.md").write_text("historical\n" * 400)
        private = base / "private-backups"
        private.mkdir()
        (private / "raw.md").write_text("raw\n" * 500)
        before = {str(p): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        report = recon.audit_project(str(self.child))
        self.assertTrue(report["needs_maintenance"])
        paths = [item["path"] for item in report["files"]]
        self.assertIn("recon/decisions/2026-12.md", paths)
        self.assertNotIn("recon/wiki/external.md", paths)
        self.assertFalse(any("private-backups" in p for p in paths))
        self.assertNotIn("私有正文", json.dumps(report, ensure_ascii=False))
        self.assertEqual(before, {str(p): p.read_bytes() for p in self.root.rglob("*") if p.is_file()})
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(recon.main(["check", str(self.root), "--json"]), 1)
        self.assertTrue(json.loads(output.getvalue())["needs_maintenance"])
        (base / "decisions/2026-12.md").write_text("small\n")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(recon.main(["check", str(self.root)]), 0)
            self.assertEqual(recon.main(["check", str(outside)]), 2)

    def test_audit_skips_symlinked_knowledge_directory_and_reports_missing_progress(self):
        base = self.root / "recon"
        base.mkdir()
        (base / "PROGRESS.md").write_text("short\n")
        external = Path(self.tmp.name) / "kb"
        external.mkdir()
        (external / "secret.md").write_text("secret\n" * 500)
        (base / "wiki").symlink_to(external, target_is_directory=True)
        self.assertEqual(len(recon.audit_project(str(self.root))["files"]), 1)
        (base / "PROGRESS.md").unlink()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(recon.main(["check", str(self.root), "--json"]), 2)

    def test_skeleton_does_not_replace_existing_project_knowledge_or_rules(self):
        recon.ensure_skeleton(str(self.root))
        paths = [self.root / "CLAUDE.md", self.root / "recon/PROGRESS.md",
                 self.root / "recon/wiki/README.md", self.root / "recon/decisions/archive.md"]
        for path in paths:
            path.write_text("用户已有内容\n")
        self.assertFalse(recon.ensure_skeleton(str(self.root)))
        for path in paths:
            self.assertEqual(path.read_text(), "用户已有内容\n")


if __name__ == "__main__":
    unittest.main()
