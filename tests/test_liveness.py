"""运行状态可见性：状态卡、卡住告警、话题名状态符号。假 bot + 可控时钟，不连 TG。"""
import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from src import liveness


def snap(state="running", tokens="↓ 1k", fp="a"):
    return liveness.Snapshot(state=state, tokens=tokens, fingerprint=fp)


class FakeBot:
    def __init__(self):
        self.next_id = 100
        self.sent, self.edited, self.deleted, self.renamed = [], [], [], []

    async def send_message(self, **kw):
        await asyncio.sleep(0)  # 像真实网络请求一样让出执行权，才能暴露并发问题
        self.next_id += 1
        self.sent.append(kw)
        return SimpleNamespace(message_id=self.next_id)

    async def edit_message_text(self, **kw):
        self.edited.append(kw)

    async def delete_message(self, **kw):
        self.deleted.append(kw["message_id"])

    async def edit_forum_topic(self, **kw):
        if "name" in kw:
            self.renamed.append(kw["name"])
        else:
            self.icons = getattr(self, "icons", []) + [(kw["message_thread_id"], kw["icon_custom_emoji_id"])]


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for p in (patch.object(liveness, "NAMES_FILE", Path(self.temp.name) / "names.json"),
                  patch.object(liveness, "CARDS_FILE", Path(self.temp.name) / "cards.json"),
                  patch.object(liveness, "_names", None),
                  patch.dict(liveness._topics, {}, clear=True),
                  patch.dict(liveness._activity, {}, clear=True),
                  patch.dict(liveness._last_tool, {}, clear=True),
                  patch.dict(liveness._active_tools, {}, clear=True),
                  patch.dict(liveness._tool_count, {}, clear=True),
                  patch.object(liveness, "_monitor", None),
                  patch.dict(liveness._user_msgs, {}, clear=True),
                  patch("src.projects.get_path", return_value="/w/demo")):
            p.start(); self.addCleanup(p.stop)
        self.bot = FakeBot()
        self.mon = liveness.Monitor(self.bot, -100)

        liveness.remember_topic_name(7, "demo")

    def at(self, t, s, size=0):
        asyncio.run(self.mon.observe(7, s, size, 1000 + t))

    def test_card_appears_after_threshold_moves_to_bottom_and_is_deleted_on_finish(self):
        self.at(0, snap(tokens="↓ 1k"))
        self.at(10, snap(tokens="↓ 2k"))
        self.assertEqual(self.bot.sent, [])                       # 不满 15 秒不打扰
        self.at(20, snap(tokens="↓ 3k"))
        self.assertEqual(len(self.bot.sent), 1)
        self.assertTrue(self.bot.sent[0]["disable_notification"])  # 静默
        self.assertIn("正在处理", self.bot.sent[0]["text"])
        card_buttons = [b.callback_data for b in self.bot.sent[0]["reply_markup"].inline_keyboard[0]]
        self.assertEqual(card_buttons, ["lv:shot:7", "lv:abort:7"])
        liveness.note_activity(7)                                  # 回复出现在卡片后面
        self.at(50, snap(tokens="↓ 4k"))
        self.assertEqual(self.bot.deleted, [])                     # 距上次挪动不足 45 秒，原地更新
        self.at(70, snap(tokens="↓ 5k"))
        self.assertEqual(self.bot.deleted, [101])
        self.assertEqual(len(self.bot.sent), 2)                    # 在底部重发
        self.at(90, snap(state="idle", tokens=""))
        self.assertEqual(self.bot.deleted, [101, 102])             # 正常结束删卡

    def test_tool_event_starts_card_immediately_and_scrolls_recent_actions(self):
        async def scenario():
            with patch.object(liveness.time, "time", return_value=2000.0):
                for i in range(6):
                    await liveness.on_tool(7, f"⚡ <code>step {i}</code>")
            return liveness._topics[7]
        topic = asyncio.run(scenario())
        self.assertEqual(len(self.bot.sent), 1)                    # 第一条工具调用立刻出卡片
        self.assertEqual(topic.state, "running")
        self.assertIn("⚡ <code>step 0</code>", self.bot.sent[0]["text"])
        self.assertEqual(self.bot.sent[0]["parse_mode"], "HTML")      # 路径不会被识别成 bot 命令链接
        text = liveness.card_text(topic, 2001.0)
        self.assertTrue(text.splitlines()[0][0] in liveness.SPINNER)
        # 收成两行：状态一行，最新一步一行（带第几步），不再列历史
        self.assertEqual(len(text.splitlines()), 2)
        self.assertIn("⚡ <code>step 5</code> · 第6步", text)
        self.assertNotIn("step 4", text)

    def test_card_has_one_main_state_and_details_only_for_actual_work(self):
        screen = "◦ Working (16s • esc to interrupt) · 1 background terminal running\n› Ask Codex"
        snap = liveness.parse_screen(screen, "codex")
        self.assertEqual(snap.terminal_active, 1)
        topic = liveness.Topic(7, state="running", turn_started=1000.0, snapshot=snap)
        self.assertIn("⚡ 1 个终端命令执行中", liveness.card_text(topic, 1016.0))
        topic.snapshot = liveness.Snapshot(state="running")
        text = liveness.card_text(topic, 1017.0)
        self.assertIn("正在处理", text)
        self.assertEqual(len(text.splitlines()), 1)
        self.assertNotIn("空闲", text)
        self.assertNotIn("暂无工具", text)
        topic.state = 'idle'
        self.assertIn("已就绪", liveness.card_text(topic, 1017.0))
        self.assertNotIn("正在处理", liveness.card_text(topic, 1017.0))

    def test_finished_tool_is_replaced_by_idle_activity_and_parallel_tool_survives(self):
        async def scenario():
            topic = liveness._topics.setdefault(7, liveness.Topic(7, state="running", turn_started=1000.0))
            topic.card_id = 55
            with patch.object(liveness.time, "time", return_value=1000.0):
                liveness.note_tool(7, "⚡ <code>first</code>", "tool-1")
            with patch.object(liveness.time, "time", return_value=1001.0):
                liveness.note_tool(7, "⚡ <code>second</code>", "tool-2")
            with patch.object(liveness.time, "time", return_value=1002.0):
                await liveness.on_tool_finished(7, "tool-2")
            after_second = self.bot.edited[-1]["text"]
            with patch.object(liveness.time, "time", return_value=1003.0):
                await liveness.on_tool_finished(7, "tool-1")
            return after_second, self.bot.edited[-1]["text"]

        after_second, after_all = asyncio.run(scenario())
        self.assertIn("first", after_second)                       # 并行的第一条仍在执行
        self.assertNotIn("second", after_second)
        self.assertIn("正在处理", after_all)
        self.assertEqual(len(after_all.splitlines()), 1)
        self.assertNotIn("first", after_all)                       # 不再残留已完成命令

    def test_tool_card_line_is_short_and_meaningful(self):
        from src.renderer import tool_card_line
        self.assertEqual(tool_card_line("Bash", {"command": "cd /x; ls", "description": "List files"}), "⚡ List files")
        self.assertEqual(tool_card_line("Bash", {"command": "cd /home/toc/SSE/workspace/code-anywhere; git status -s"}),
                         "⚡ <code>git status -s</code>")
        self.assertEqual(tool_card_line("Bash", {"command": "sleep 3; cd /a/b && export X=1; grep -n x f"}),
                         "⚡ <code>grep -n x f</code>")
        self.assertEqual(tool_card_line("Read", {"file_path": "/a/b/src/liveness.py"}), "📖 读 <code>liveness.py</code>")
        self.assertTrue(tool_card_line("Bash", {"command": "x" * 80}).endswith("…</code>"))
        self.assertEqual(tool_card_line("mcp__browser__browser_navigate", {"url": "https://a.io"}), "🖥 navigate https://a.io")

    def test_concurrent_updates_send_only_one_card(self):
        async def scenario():
            topic = liveness._topics.setdefault(7, liveness.Topic(7))
            topic.turn_started, topic.state = 1000.0, "running"
            await asyncio.gather(self.mon.update_card(topic, 1020.0, force=True),
                                 self.mon.update_card(topic, 1020.0, force=True))
        asyncio.run(scenario())
        self.assertEqual(len(self.bot.sent), 1)

    def test_native_turn_survives_spinner_gap_and_worker_restart(self):
        from src import api_server, backends, turn_status

        async def scenario():
            topic = liveness.Topic(7, state='running', turn_started=1000.0,
                                   card_id=55, card_posted=1000.0)
            liveness._topics[7] = topic
            # A recovered watcher may have no in-memory lifecycle yet.
            info = {'topic_id': 7, 'tmux_pane': '%7', 'cwd': '/w/demo', 'backend': 'codex'}
            with patch.dict(api_server.terminal_sessions, {'sid': info}, clear=True), \
                 patch.object(backends, 'get_backend', return_value='codex'), \
                 patch.object(backends, 'command', AsyncMock(return_value='• Progress reply\n› Ask Codex to do anything')), \
                 patch.object(liveness, 'codex_usage', return_value=(None, 0)), \
                 patch.object(liveness, '_pending_permission_events', return_value=[]), \
                 patch.object(turn_status, 'get', return_value={'activity': 'running'}):
                await self.mon.tick(1020.0)
                self.assertEqual(topic.state, 'running')
                self.assertEqual(topic.card_id, 55)
                self.assertEqual(self.bot.deleted, [])
                # A real completion must still remove the card.
                info['turn_status'] = {'activity': 'idle'}
                await self.mon.tick(1030.0)
                self.assertEqual(topic.state, 'idle')
                self.assertIsNone(topic.card_id)
                self.assertEqual(self.bot.deleted, [55])

        asyncio.run(scenario())

    def test_race_reproduces_without_lock(self):
        async def scenario():
            topic = liveness._topics.setdefault(7, liveness.Topic(7))
            topic.turn_started, topic.state = 1000.0, "running"
            await asyncio.gather(self.mon._update_card(topic, 1020.0, True),
                                 self.mon._update_card(topic, 1020.0, True))
        asyncio.run(scenario())
        self.assertEqual(len(self.bot.sent), 2)                    # 不加锁就会各发一张

    def test_turn_finishing_while_card_is_resent_leaves_no_running_orphan(self):
        class BlockingSendBot(FakeBot):
            def __init__(self):
                super().__init__()
                self.send_started = asyncio.Event()
                self.release_send = asyncio.Event()

            async def send_message(self, **kw):
                self.send_started.set()
                await self.release_send.wait()
                return await super().send_message(**kw)

        async def scenario():
            bot = BlockingSendBot()
            mon = liveness.Monitor(bot, -100)
            topic = liveness._topics.setdefault(7, liveness.Topic(7))
            topic.turn_started, topic.state = 1000.0, "running"
            topic.card_id, topic.card_posted, topic.card_activity = 55, 1000.0, 0
            liveness._activity[7] = 1                              # 强制走“删旧卡→底部重发”

            resend = asyncio.create_task(mon.update_card(topic, 1100.0, force=True))
            await bot.send_started.wait()                          # 新卡发送请求已经在途
            topic.state = "idle"
            finish = asyncio.create_task(mon.on_change(topic, "running", 1101.0))
            bot.release_send.set()
            await asyncio.gather(resend, finish)
            return bot, topic

        bot, topic = asyncio.run(scenario())
        self.assertEqual(len(bot.sent), 1)                         # 竞态确实走到了重发
        self.assertEqual(bot.deleted, [55, 101])                  # 新发出的陈旧卡立即被清掉
        self.assertIsNone(topic.card_id)
        self.assertIsNone(topic.turn_started)
        self.assertEqual(topic.state, "idle")
        self.assertEqual(liveness.CARDS_FILE.read_text(), "{}")

    def test_stall_alert_once_with_buttons_and_recovery(self):
        self.at(0, snap(tokens="↓ 1k"))
        for t in range(10, 300, 10):
            self.at(t, snap(tokens="↓ 1k"))                        # 计时在走但 token/屏幕不动
        self.assertEqual(liveness._topics[7].state, "running")
        self.at(310, snap(tokens="↓ 1k"))
        self.assertEqual(liveness._topics[7].state, "stalled")
        alerts = [m for m in self.bot.sent if "疑似卡住" in m["text"] and not m["disable_notification"]]
        self.assertEqual(len(alerts), 1)
        self.assertFalse(alerts[0]["disable_notification"])       # 告警要提醒
        buttons = [b.callback_data for b in alerts[0]["reply_markup"].inline_keyboard[0]]
        self.assertEqual(buttons, ["lv:shot:7", "lv:abort:7"])
        self.at(320, snap(tokens="↓ 1k"))
        self.assertEqual(len([m for m in self.bot.sent if "疑似卡住" in m["text"]]), 1)  # 只告警一次
        self.at(330, snap(tokens="↓ 9k"))                          # 有进展了
        self.assertTrue(any("已恢复" in e["text"] for e in self.bot.edited))

    def test_title_follows_state_with_debounce_and_gap(self):
        self.at(0, snap())
        self.at(10, snap(tokens="↓ 2k"))
        self.assertEqual(self.bot.renamed, [])                     # 稳定不足 20 秒
        self.at(20, snap(tokens="↓ 3k"))
        self.assertEqual(self.bot.renamed, ["demo 🟢"])
        self.at(30, snap(state="idle", tokens=""))
        self.at(55, snap(state="idle", tokens=""))
        self.assertEqual(self.bot.renamed, ["demo 🟢"])            # 距上次改名不足 60 秒
        self.at(85, snap(state="idle", tokens=""))
        self.assertEqual(self.bot.renamed, ["demo 🟢", "demo"])

    def test_title_not_starved_by_card_budget(self):
        for _ in range(liveness.BUDGET):
            self.mon._spend()                                       # 卡片把额度用完了
        self.at(0, snap())
        self.at(25, snap(tokens="↓ 2k"))
        self.assertEqual(self.bot.renamed, ["demo 🟢"])

    def test_leftover_cards_deleted_on_start_and_only_one_card_per_topic(self):
        liveness.CARDS_FILE.write_text('{"7": 55, "9": 66}')       # 上次运行留下的卡
        asyncio.run(self._run_one_tick())
        self.assertEqual(sorted(self.bot.deleted), [55, 66])
        self.at(0, snap()); self.at(20, snap(tokens="↓ 2k")); self.at(40, snap(tokens="↓ 3k"))
        self.assertEqual(len(self.bot.sent), 1)                    # 一直只有一张卡，原地更新
        self.assertEqual(liveness.CARDS_FILE.read_text(), '{"7": 101}')

    def test_private_restart_reuses_active_card_and_cleans_up_completed_cards(self):
        from src import api_server, backends, turn_status

        async def scenario():
            liveness.CARDS_FILE.write_text('{"7": 55, "9": 66}')
            mon = liveness.Monitor(self.bot, 42)
            info = {'topic_id': 7, 'tmux_pane': '%7', 'cwd': '/w/demo', 'backend': 'codex'}
            screen = AsyncMock(return_value='• Progress reply\n› Ask Codex to do anything')
            native = {'activity': 'running'}
            with patch.dict(api_server.terminal_sessions, {'sid': info}, clear=True), \
                 patch.object(backends, 'get_backend', return_value='codex'), \
                 patch.object(backends, 'command', screen), \
                 patch.object(turn_status, 'get', return_value=native):
                with patch.object(liveness.asyncio, 'sleep', AsyncMock(side_effect=asyncio.CancelledError)):
                    with self.assertRaises(asyncio.CancelledError):
                        await mon.run()
                self.assertEqual(self.bot.sent, [])
                self.assertEqual(self.bot.deleted, [66])
                self.assertEqual([m['message_id'] for m in self.bot.edited], [55])
                self.assertEqual(liveness.CARDS_FILE.read_text(), '{"7": 55}')
                native['activity'] = 'idle'
                await mon.tick()
                self.assertEqual(self.bot.deleted, [66, 55])
                self.assertEqual(liveness.CARDS_FILE.read_text(), '{}')

        asyncio.run(scenario())

    def test_unknown_topic_name_is_never_touched(self):
        asyncio.run(self.mon.observe(8, snap(), 0, 1000))
        asyncio.run(self.mon.observe(8, snap(tokens="↓ 9k"), 0, 1100))
        self.assertEqual(self.bot.renamed, [])

    def test_restart_restores_leftover_prefix(self):
        liveness._load_names()["7"]["applied"] = "demo 🟢"        # 重启前挂着 🟢
        asyncio.run(self._run_one_tick())
        self.at(30, liveness.Snapshot())                           # 首次采样：状态判为空闲
        self.assertEqual(self.bot.renamed, [])
        self.at(60, liveness.Snapshot())                           # 稳定 20 秒后恢复原名
        self.assertEqual(self.bot.renamed, ["demo"])

    async def _run_one_tick(self):
        with patch.object(liveness.Monitor, "tick", AsyncMock(side_effect=asyncio.CancelledError)):
            with self.assertRaises(asyncio.CancelledError):
                await self.mon.run()


class PrivateModeTests(unittest.TestCase):
    """私聊 Thread 用输入框键盘，状态卡保持同一条消息。"""
    def test_private_card_updates_in_place_after_project_replies(self):
        bot = FakeBot()
        async def scenario():
            with tempfile.TemporaryDirectory() as directory, \
                 patch.dict(liveness._topics, {}, clear=True), patch.dict(liveness._last_tool, {}, clear=True), \
                 patch.dict(liveness._active_tools, {}, clear=True), patch.dict(liveness._tool_count, {}, clear=True), \
                 patch.dict(liveness._activity, {}, clear=True), patch.object(liveness, "_monitor", None), \
                 patch.object(liveness, "CARDS_FILE", Path(directory) / "cards.json"):
                mon = liveness.Monitor(bot, 42)                    # 正数 = 私聊
                handled = await liveness.on_tool(7, "⚡ <code>ls</code>")
                topic = liveness._topics[7]
                first_card = topic.card_id
                for seconds in (10, 50, 100):
                    liveness.note_activity(7)
                    await mon.update_card(topic, topic.turn_started + seconds, force=True)
                return handled, first_card, topic.card_id
        handled, first_card, card_now = asyncio.run(scenario())
        self.assertTrue(handled)                                    # 不另发工具消息
        self.assertEqual(len(bot.sent), 1)
        self.assertEqual(bot.deleted, [])
        self.assertEqual(card_now, first_card)
        self.assertEqual([m['message_id'] for m in bot.edited], [first_card] * 3)
        self.assertTrue(all(m['reply_markup'] is None for m in bot.sent + bot.edited))

    def test_private_stall_alert_does_not_repeat_composer_controls(self):
        bot = FakeBot()
        with patch.object(liveness, "_monitor", None):
            mon = liveness.Monitor(bot, 42)
            asyncio.run(mon.send_alert(liveness.Topic(7, last_progress=1000), 1300))
        self.assertIsNone(bot.sent[0]['reply_markup'])

    def test_live_elapsed_ticks_with_own_clock(self):
        topic = liveness.Topic(7, state="running", turn_started=1000.0)
        topic.snapshot = liveness.Snapshot(state="running", elapsed="5s")
        self.assertIn("1分05秒", liveness.card_text(topic, 1065.0, live=True))
        self.assertIn("5s", liveness.card_text(topic, 1065.0))

    def test_stopped_draft_maps_to_topic(self):
        self.assertEqual(liveness.topic_for_stopped_draft({"message_thread_id": 4705, "draft_id": 4705}), 4705)
        self.assertEqual(liveness.topic_for_stopped_draft({"draft_id": liveness.draft_id(4704, 37)}), 4704)


class ReactionTests(unittest.TestCase):
    def test_done_marks_all_pending_messages_and_abort_does_not(self):
        bot = FakeBot(); bot.reactions = []
        async def set_message_reaction(**kw):
            bot.reactions.append((kw["message_id"], kw["reaction"][0].emoji))
        bot.set_message_reaction = set_message_reaction
        async def scenario():
            with patch.dict(liveness._user_msgs, {}, clear=True), patch.object(liveness, "_monitor", None):
                liveness.Monitor(bot, -100)
                liveness.note_user_message(7, 11); liveness.note_user_message(7, 12)
                liveness.turn_finished(7)
                liveness.note_user_message(8, 21)
                with patch.dict(liveness._topics, {8: liveness.Topic(8)}):
                    liveness.note_abort(8)
                liveness.turn_finished(8)
                await asyncio.sleep(0.05)
        asyncio.run(scenario())
        self.assertEqual(sorted(bot.reactions), [(11, "👌"), (12, "👌")])


class FloodTests(unittest.TestCase):
    def test_formal_reply_waits_and_resends_on_flood(self):
        from telegram.error import RetryAfter
        from src import api_server
        send = AsyncMock(side_effect=[RetryAfter(3), SimpleNamespace(message_id=1)])
        with patch.object(api_server, "_bot", SimpleNamespace(send_message=send)), \
             patch.object(api_server.asyncio, "sleep", AsyncMock()) as sleep, \
             patch.object(liveness, "note_flood") as flood:
            result = asyncio.run(api_server._tg_send(chat_id=1, text="✦ hi"))
        self.assertEqual(result.message_id, 1)
        self.assertEqual(send.await_count, 2)                      # 等待后重发，没丢
        sleep.assert_awaited_once_with(4)
        flood.assert_called_once_with(3)

    def test_monitor_budget_stops_calls(self):
        self.addCleanup(setattr, liveness, "_monitor", liveness._monitor)
        mon = liveness.Monitor(FakeBot(), -100)
        for _ in range(liveness.BUDGET):
            mon._spend()
        self.assertTrue(mon._paused())
        mon._calls.clear()
        self.assertFalse(mon._paused())
        liveness.note_flood(30)
        self.assertTrue(mon._paused())


class CodexUsageTests(unittest.TestCase):
    def test_context_and_turn_tokens_from_transcript(self):
        import json as _json
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rollout.jsonl"
            event = lambda used, out: _json.dumps({"type": "event_msg", "payload": {"type": "token_count", "info": {
                "total_token_usage": {"output_tokens": out}, "last_token_usage": {"input_tokens": used},
                "model_context_window": 200000}}}) + "\n"
            path.write_text(event(50000, 1000) + event(150000, 4200))
            self.assertEqual(liveness.codex_usage(str(path)), (75, 4200))
        self.assertEqual(liveness.codex_usage(None), (None, 0))
        self.assertEqual(liveness.human_tokens(3200), "3.2k")


class TextTests(unittest.TestCase):
    def test_base_title_strips_status_prefix(self):
        self.assertEqual(liveness.base_title("🟢 digital-buddy-ios"), "digital-buddy-ios")
        self.assertEqual(liveness.base_title("digital-buddy-ios 🟢"), "digital-buddy-ios")
        self.assertEqual(liveness.titled("demo", "idle"), "demo")
        self.assertEqual(liveness.titled("demo", "stalled"), "demo 🔴")
        # 名字不缩写，只在末尾加灯
        self.assertEqual(liveness.titled("digital-buddy-seatalk", "running"), "digital-buddy-seatalk 🟢")

    def test_tool_note_keeps_rendered_html_single_line(self):
        # 卡片以 HTML 发送，命令要留在 <code> 里（否则路径会被识别成 bot 命令）；只去掉换行
        with patch.dict(liveness._last_tool, {}, clear=True), patch.dict(liveness._active_tools, {}, clear=True):
            liveness.note_tool(3, "⚡ <code>git status &amp;&amp;\nls</code>", "tool-1")
            self.assertEqual(liveness._last_tool[3][-1][0], "⚡ <code>git status &amp;&amp; ls</code>")


if __name__ == "__main__":
    unittest.main()
