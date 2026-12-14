"""provision/setup.py pure helpers; no network, no filesystem outside temp dirs."""
import importlib.util
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "provision_setup", Path(__file__).resolve().parent.parent / "provision" / "setup.py")
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)

BODY = "## 规则\n- 一句话 + md"


class MergeBlockTests(unittest.TestCase):
    def test_empty_file_gets_block(self):
        merged = setup.merge_block("", BODY)
        self.assertTrue(merged.startswith(setup.BEGIN) and merged.rstrip().endswith(setup.END))

    def test_user_content_preserved_and_rerun_is_stable(self):
        merged = setup.merge_block("# 我的规则\n自己写的\n", BODY)
        self.assertIn("自己写的", merged)
        self.assertEqual(setup.merge_block(merged, BODY), merged)

    def test_block_replaced_in_place(self):
        merged = setup.merge_block(f"前\n{setup.BEGIN}\n旧\n{setup.END}\n后\n", BODY)
        self.assertEqual(merged, f"前\n{setup.BEGIN}\n{BODY}\n{setup.END}\n后\n")

    def test_unmarked_copy_is_adopted_not_duplicated(self):
        merged = setup.merge_block(f"# 全局规则\n\n{BODY}\n", BODY)
        self.assertEqual(merged.count("一句话 + md"), 1)
        self.assertIn(setup.BEGIN, merged)

    def test_shared_browser_policy_is_last_resort(self):
        rules = (setup.TEMPLATES / "global-rules.md").read_text()
        skill = (setup.TEMPLATES / "skills" / "shared-browser" / "SKILL.md").read_text()
        for text in (rules, skill):
            self.assertIn("最后手段", text)
            self.assertIn("API", text)
            self.assertIn("CLI", text)
            self.assertIn("看页面/界面/布局", text)
        self.assertIn("不要仅为看图启用共享浏览器", rules)
        self.assertIn("“打开看看”“看一下界面”不构成使用条件", skill)

    def test_rules_describe_stateless_vision_tool(self):
        rules = (setup.TEMPLATES / "global-rules.md").read_text()
        self.assertIn("vision MCP", rules)
        self.assertIn("`read_image(path)`", rules)
        self.assertIn("全新的 GPT/Codex 临时会话", rules)
        self.assertIn("不 resume", rules)

    def test_repo_hygiene_policy_requires_clean_pushed_worktrees(self):
        rules = (setup.TEMPLATES / "global-rules.md").read_text()
        self.assertIn("开工先运行 `git status --short --branch`", rules)
        self.assertIn("立即做单一职责提交并推送", rules)
        self.assertIn("不要未经核对使用 `git add -A`、`git add .`", rules)
        self.assertIn("自己的工作区干净且分支已推送并与远端同步", rules)
        self.assertIn("不要靠长期 stash 或未跟踪文件保存", rules)


class EnvTests(unittest.TestCase):
    def test_update_in_place_including_commented_key(self):
        text = "# Token\nBOT_TOKEN=old\n# CHAT_ID=\nALLOWED_USERS=0\n"
        updated = setup.update_env(text, {"BOT_TOKEN": "new", "CHAT_ID": "-100", "BOT_PORT": "5000"})
        self.assertEqual(updated, "# Token\nBOT_TOKEN=new\nCHAT_ID=-100\nALLOWED_USERS=0\nBOT_PORT=5000\n")


class GroupMessageTests(unittest.TestCase):
    def test_picks_latest_human_message(self):
        updates = [
            {"update_id": 1, "message": {"chat": {"id": 5, "type": "private"}, "from": {"id": 9}}},
            {"update_id": 2, "message": {"chat": {"id": -100, "type": "supergroup", "title": "G", "is_forum": True},
                                         "from": {"id": 9, "username": "me"}}},
            {"update_id": 3, "message": {"chat": {"id": -100, "type": "supergroup"}, "from": {"id": 7, "is_bot": True}}},
        ]
        self.assertEqual(setup.find_group_message(updates),
                         {"chat_id": -100, "title": "G", "is_forum": True, "private": False, "user_id": 9, "user": "me", "thread_id": None})

    def test_private_message_selects_private_thread_mode(self):
        found = setup.find_group_message([{"update_id": 1, "message": {"chat": {"id": 9, "type": "private"},
                                                                       "from": {"id": 9, "username": "me"}}}])
        self.assertEqual((found["chat_id"], found["private"], found["is_forum"]), (9, True, True))
        found = setup.find_group_message([{"update_id": 2, "message": {"chat": {"id": 9, "type": "private"},
                                                                       "from": {"id": 9}, "message_thread_id": 77}}])
        self.assertEqual(found["thread_id"], 77)   # 识别完删掉这个自动新建的临时 Thread

    def test_private_mode_requires_threaded_mode(self):
        from unittest.mock import patch
        with patch.object(setup, "tg", return_value={"has_topics_enabled": False}):
            self.assertIn("Threaded Mode", setup.check_group("t", 9, 1)[0])
        with patch.object(setup, "tg", return_value={"has_topics_enabled": True}):
            self.assertEqual(setup.check_group("t", 9, 1), [])


class AvatarTests(unittest.TestCase):
    def test_new_bot_gets_avatar_existing_left_alone(self):
        from unittest.mock import patch
        with patch.object(setup, "tg", return_value={"total_count": 0}), patch.object(setup, "ask", return_value=True), \
             patch.object(setup, "tg_upload", return_value=True) as upload:
            setup.ensure_avatar("t", {"id": 1})
        self.assertEqual(upload.call_args.args[1], "setMyProfilePhoto")
        self.assertEqual(upload.call_args.kwargs["photo"], {"type": "static", "photo": "attach://avatar"})
        with patch.object(setup, "tg", return_value={"total_count": 1}), patch.object(setup, "tg_upload") as upload:
            setup.ensure_avatar("t", {"id": 1})
        upload.assert_not_called()
        self.assertTrue(setup.AVATAR.exists())


class UninstallTests(unittest.TestCase):
    def test_never_stops_a_service_installed_elsewhere(self):
        # 临时 HOME 下卸载时，不能按服务名把机器上真正在跑的桥接停掉（2026-10-24 事故）
        import tempfile
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as home, patch.object(setup, "HOME", Path(home)), \
             patch.object(setup, "BIN", Path(home) / ".local/bin"), patch.object(setup, "IS_MAC", False), \
             patch.object(setup, "which", return_value=None), patch.object(setup, "run") as run:
            setup.uninstall()
        self.assertFalse(any("systemctl" in c.args[0] for c in run.call_args_list))


class ServiceCutoverTests(unittest.TestCase):
    def _legacy_home(self, home: str) -> Path:
        unit_dir = Path(home) / ".config/systemd/user"
        unit_dir.mkdir(parents=True)
        (unit_dir / "code-anywhere.service").write_text(
            f"WorkingDirectory={setup.REPO}\n"
        )
        return unit_dir

    def test_guardian_bootstrap_failure_does_not_write_units_or_stop_legacy(self):
        with tempfile.TemporaryDirectory() as home:
            unit_dir = self._legacy_home(home)
            calls = []

            def fake_run(cmd, **kwargs):
                calls.append(cmd)
                if cmd[:3] == ["git", "-C", str(setup.REPO)]:
                    return SimpleNamespace(returncode=0, stdout="deadbeef\n")
                if "bootstrap-guardian.py" in " ".join(cmd):
                    return SimpleNamespace(returncode=1, stdout="")
                if cmd[-2:] == ["is-active", "code-anywhere"]:
                    return SimpleNamespace(returncode=0, stdout="active\n")
                return SimpleNamespace(returncode=0, stdout="inactive\n")

            with patch.object(setup, "HOME", Path(home)), patch.object(setup, "IS_MAC", False), \
                 patch.object(setup, "run", side_effect=fake_run), patch.object(setup, "ask", return_value=True), \
                 patch.object(setup, "CHECK_ONLY", False), patch.object(setup, "PROBLEMS", []):
                setup.step_service()

            self.assertFalse((unit_dir / "code-anywhere-telegram-gateway.service").exists())
            self.assertFalse(any(cmd[:5] == ["systemctl", "--user", "disable", "--now", "code-anywhere"]
                                 for cmd in calls))

    def test_cutover_bootstraps_before_stopping_legacy(self):
        with tempfile.TemporaryDirectory() as home:
            unit_dir = self._legacy_home(home)
            calls = []
            split_active = set()
            legacy_active = True

            def fake_run(cmd, **kwargs):
                nonlocal legacy_active
                calls.append(cmd)
                if cmd[:3] == ["git", "-C", str(setup.REPO)]:
                    return SimpleNamespace(returncode=0, stdout="deadbeef\n")
                if "bootstrap-guardian.py" in " ".join(cmd):
                    return SimpleNamespace(returncode=0, stdout="")
                if cmd[:3] == ["systemctl", "--user", "is-enabled"]:
                    return SimpleNamespace(returncode=1, stdout="disabled\n")
                if cmd[:3] == ["systemctl", "--user", "is-active"]:
                    unit = cmd[-1]
                    active = legacy_active if unit == "code-anywhere" else unit in split_active
                    return SimpleNamespace(returncode=0 if active else 3,
                                           stdout="active\n" if active else "inactive\n")
                if cmd[:5] == ["systemctl", "--user", "disable", "--now", "code-anywhere"]:
                    legacy_active = False
                if cmd[:3] == ["systemctl", "--user", "restart"]:
                    split_active.add(cmd[-1])
                if cmd[:3] == ["loginctl", "show-user", setup.os.environ.get("USER", "")]:
                    return SimpleNamespace(returncode=0, stdout="Linger=yes\n")
                return SimpleNamespace(returncode=0, stdout="")

            with patch.object(setup, "HOME", Path(home)), patch.object(setup, "IS_MAC", False), \
                 patch.object(setup, "run", side_effect=fake_run), patch.object(setup, "ask", return_value=True), \
                 patch.object(setup, "CHECK_ONLY", False), patch.object(setup, "PROBLEMS", []):
                setup.step_service()

            rendered = unit_dir / "code-anywhere-guardian.service"
            self.assertTrue(rendered.exists())
            bootstrap_index = next(i for i, cmd in enumerate(calls) if "bootstrap-guardian.py" in " ".join(cmd))
            stop_index = calls.index(["systemctl", "--user", "disable", "--now", "code-anywhere"])
            target_index = calls.index(["systemctl", "--user", "enable", "--now", "code-anywhere.target"])
            self.assertLess(bootstrap_index, stop_index)
            self.assertLess(stop_index, target_index)


class RenderTests(unittest.TestCase):
    def test_service_unit_has_no_placeholders(self):
        expected = {
            "code-anywhere-telegram-gateway.service": "src.telegram_gateway.main",
            "code-anywhere-runtime.service": "src.runtime.main",
            "code-anywhere-guardian.service": "src.guardian.main",
        }
        for template, module in expected.items():
            unit = setup.render(template, REPO="/r", PATH="/p")
            self.assertNotIn("{{", unit)
            self.assertIn(f"ExecStart=/r/.venv/bin/python -m {module}", unit)
            self.assertIn("KillMode=process", unit)
            if module != "src.telegram_gateway.main":
                self.assertIn("CODE_ANYWHERE_NO_BOT_TOKEN=1", unit)
                self.assertNotIn("Requires=code-anywhere-telegram-gateway", unit)
        target = setup.render("code-anywhere.target", REPO="/r", PATH="/p")
        self.assertNotIn("{{", target)
        self.assertIn("code-anywhere-guardian.service", target)

    def test_issue_desk_config_renders_template_completely(self):
        # issue-desk 的规则由 scripts/issue-desk-config 按平台和仓库表生成，不能留占位符
        import os, subprocess, tempfile
        with tempfile.TemporaryDirectory() as home:
            subprocess.run([str(setup.REPO / "scripts" / "issue-desk-config"), "--platform", "github",
                            "--repo", "alan/app|App|area:app|app", "--workspace", f"{home}/ws"],
                           env={**os.environ, "HOME": home, "PATH": "/usr/bin:/bin"}, check=True, capture_output=True)
            text = Path(home, "ws/issue-desk/CLAUDE.md").read_text()
        self.assertNotIn("{{", text)
        self.assertIn(f"{home}/.codex/AGENTS.md", text)
        self.assertIn("gh issue create -R", text)
        self.assertIn("| App | `alan/app` | `area:app` | app |", text)


class DependencyTests(unittest.TestCase):
    def test_package_manager_detection(self):
        only = lambda *names: (lambda n: n in names)
        self.assertEqual(setup.package_install_command(["tmux"], False, only("dnf", "yum")), "sudo dnf install -y tmux")
        self.assertTrue(setup.package_install_command(["tmux", "git"], False, only("apt-get")).endswith("install -y tmux git"))
        self.assertEqual(setup.package_install_command(["tmux"], True, only("brew")), "brew install tmux")
        self.assertIsNone(setup.package_install_command(["tmux"], True, only()))
        self.assertIsNone(setup.package_install_command(["tmux"], False, only()))

    def test_node_picks_latest_of_major(self):
        index = [{"version": "v23.1.0"}, {"version": "v22.23.4"}, {"version": "v22.1.0"}]
        self.assertEqual(setup.node_dist_name(index, "linux", "x86_64"),
                         ("v22.23.4", "node-v22.23.4-linux-x64.tar.xz"))
        self.assertEqual(setup.node_dist_name(index, "darwin", "arm64")[1], "node-v22.23.4-darwin-arm64.tar.xz")


if __name__ == "__main__":
    unittest.main()
