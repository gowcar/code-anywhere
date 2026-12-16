"""recon project-root resolution and SessionStart context tests."""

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


if __name__ == "__main__":
    unittest.main()
