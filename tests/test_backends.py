"""Protocol/routing regressions; no gateway requests or real Telegram writes."""
import asyncio
from collections import defaultdict, deque
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from src import backends, api_server, bot, cli_delivery


def item(kind, text, uid='msg-1'):
    return {'type': 'event_msg', 'payload': {'type': 'item_completed', 'item': {
        'type': kind, 'id': uid, 'content': [{'type': 'Text', 'text': text}]}}}


class ClaudeLaunchArgsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write(self, name, mode):
        (self.root / '.claude').mkdir(exist_ok=True)
        (self.root / '.claude' / name).write_text(json.dumps({'permissions': {'defaultMode': mode}}))

    def test_plain_claude_without_project_settings(self):
        self.assertEqual(backends.claude_launch_args(str(self.root)), ['claude'])

    def test_project_bypass_adds_cli_flag(self):
        self.write('settings.json', 'bypassPermissions')
        self.assertEqual(backends.claude_launch_args(str(self.root)),
                         ['claude', '--dangerously-skip-permissions', '--settings', backends.CLAUDE_FULL_SETTINGS])

    def test_local_settings_override_shared_bypass(self):
        self.write('settings.json', 'bypassPermissions')
        self.write('settings.local.json', 'default')
        self.assertEqual(backends.claude_launch_args(str(self.root)), ['claude'])


class TrustPromptTests(unittest.TestCase):
    CLAUDE = (" Quick safety check: Is this a project you created or one you trust?\n"
              " ❯ No, exit\n   Yes, I trust this folder\n Enter to confirm · Esc to cancel")
    CODEX = ("  Trust this folder? Codex can read, edit, and run files here\n"
             "› 1. Trust and continue\n  2. Quit\n  enter continue · esc quit")

    def test_claude_default_is_exit(self):
        self.assertEqual(bot._trust_prompt_state(self.CLAUDE), (True, False))
        moved = self.CLAUDE.replace(' ❯ No, exit\n   Yes', '   No, exit\n ❯ Yes')
        self.assertEqual(bot._trust_prompt_state(moved), (True, True))

    def test_codex_default_is_trust(self):
        self.assertEqual(bot._trust_prompt_state(self.CODEX), (True, True))

    def test_normal_screen_has_no_prompt(self):
        self.assertEqual(bot._trust_prompt_state('❯ \n  -- INSERT --'), (False, False))


class ClaudeStartupDeliveryTests(unittest.TestCase):
    def test_late_session_start_is_still_awaited(self):
        clock = [0.0]

        async def advance(seconds):
            clock[0] += seconds
            if clock[0] >= 10:
                api_server.terminal_sessions['late'] = {'tmux_pane': '%24', 'backend': 'claude'}

        with patch.dict(api_server.terminal_sessions, {}, clear=True), \
             patch.object(bot.time, 'time', side_effect=lambda: clock[0]), \
             patch.object(bot.asyncio, 'sleep', side_effect=advance):
            self.assertEqual(asyncio.run(bot._hook_session_for_pane('%24')), 'late')
        self.assertGreaterEqual(clock[0], 10)

    def test_existing_claude_draft_is_distinct_from_empty_prompt(self):
        rule = '─' * 50
        self.assertFalse(bot._claude_composer_has_draft(f'{rule}\n❯ \n{rule}\n-- INSERT --'))
        self.assertTrue(bot._claude_composer_has_draft(f'{rule}\n❯ 首条未提交指令\n{rule}\n-- INSERT --'))
        self.assertFalse(bot._claude_composer_has_draft(f'❯ 已发送的历史消息\n{rule}\n❯ \n{rule}'))

    def test_dead_pane_is_rejected_before_recycled_tty_process_check(self):
        processes = AsyncMock(return_value=['claude'])
        with patch.object(bot.backends, 'command', AsyncMock(return_value='1')), \
             patch.object(bot.backends, 'pane_processes', processes):
            self.assertFalse(asyncio.run(bot._pane_has_backend('%20', '/nfc')))
        processes.assert_not_awaited()

    def test_live_pane_still_checks_selected_backend_process(self):
        with patch.object(bot.backends, 'command', AsyncMock(return_value='0')), \
             patch.object(bot.backends, 'get_backend', return_value='claude'), \
             patch.object(bot.backends, 'pane_processes', AsyncMock(return_value=['314912'])):
            self.assertTrue(asyncio.run(bot._pane_has_backend('%24', '/nfc')))


class HookSessionTests(unittest.TestCase):
    def test_prefers_hook_registered_claude_session_for_pane(self):
        sessions = {'old': {'tmux_pane': '%1', 'backend': 'codex'},
                    'new': {'tmux_pane': '%1'}, 'other': {'tmux_pane': '%2'}}
        with patch.dict(api_server.terminal_sessions, sessions, clear=True):
            self.assertEqual(asyncio.run(bot._hook_session_for_pane('%1', wait=0.1)), 'new')
            self.assertIsNone(asyncio.run(bot._hook_session_for_pane('%9', wait=0.1)))


class ClaudeLateWatcherTests(unittest.TestCase):
    def test_injection_offsets_pick_grown_log_not_newer_old_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            target, other = folder / 'target.jsonl', folder / 'other.jsonl'
            target.write_text('{}\n'); other.write_text('{}\n')
            with patch('src.projects.claude_dir', return_value=folder):
                offsets = backends.claude_transcript_offsets('/p')
            target.write_text('{}\n{"new": 1}\n')
            os_time = target.stat().st_mtime - 100
            import os; os.utime(target, (os_time, os_time))  # old session is "newer" by mtime
            started = {}

            async def fake_watch(sid, path, *args, start_pos=None):
                started[sid] = start_pos

            with patch('src.projects.claude_dir', return_value=folder), \
                 patch('src.projects.get_topic', return_value=7), \
                 patch.object(backends, 'get_backend', return_value='claude'), \
                 patch.object(backends, 'claude_session', AsyncMock(return_value=None)), \
                 patch.object(backends, 'pane_processes', AsyncMock(return_value=['claude'])), \
                 patch.object(api_server, '_watch_transcript', fake_watch), \
                 patch.object(api_server, '_bot', object()), \
                 patch.object(api_server.config, 'CHAT_ID', 34), \
                 patch.dict(api_server.terminal_sessions, {}, clear=True):
                ok = asyncio.run(api_server.register_pane_watcher('%1', '/p', start_offsets=offsets))
                self.assertTrue(ok)
                self.assertEqual(api_server.terminal_sessions['target']['tmux_pane'], '%1')
            self.assertEqual(started, {'target': 3})
            api_server._watchers.pop('target', None)


class WatchResumeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for p in (patch.object(api_server, 'WATCH_OFFSETS_FILE', self.root / 'offsets.json'),
                  patch.object(api_server, '_watch_offsets', None)):
            p.start(); self.addCleanup(p.stop)

    def test_saved_offset_round_trip_and_limits(self):
        log = self.root / 'a.jsonl'
        api_server.save_watch_offset(str(log), 100)
        api_server._watch_offsets = None  # 模拟重启后从磁盘读取
        self.assertEqual(api_server.saved_watch_offset(str(log), 150), 100)
        self.assertIsNone(api_server.saved_watch_offset(str(log), 50))  # 文件被截断
        self.assertIsNone(api_server.saved_watch_offset(str(log), 100 + api_server.WATCH_RESUME_MAX_BACKLOG + 1))
        api_server._offsets()[str(log.resolve())][1] -= api_server.WATCH_RESUME_MAX_AGE + 1
        self.assertIsNone(api_server.saved_watch_offset(str(log), 150))

    def test_recovery_resumes_from_saved_offset(self):
        folder = self.root / 'proj'; folder.mkdir()
        log = folder / 'sid.jsonl'
        log.write_text('{"a": 1}\n{"b": 2}\n')
        api_server.save_watch_offset(str(log), 9)
        started = []

        async def fake_watch(sid, path, *args, start_pos=None):
            started.append(start_pos)

        with patch('src.projects.claude_dir', return_value=folder), \
             patch('src.projects.get_topic', return_value=7), \
             patch.object(backends, 'get_backend', return_value='claude'), \
             patch.object(backends, 'claude_session', AsyncMock(return_value=None)), \
             patch.object(backends, 'pane_processes', AsyncMock(return_value=['claude'])), \
             patch.object(api_server, '_watch_transcript', fake_watch), \
             patch.object(api_server, '_bot', object()), \
             patch.object(api_server.config, 'CHAT_ID', 34), \
             patch.dict(api_server.terminal_sessions, {}, clear=True):
            asyncio.run(api_server.register_pane_watcher('%1', '/p', resume_saved=True))
            asyncio.run(api_server.register_pane_watcher('%1', '/p'))  # 非恢复场景仍从末尾开始
        api_server._watchers.pop('sid', None)
        self.assertEqual(started, [9, log.stat().st_size])

    def test_stop_watchers_cancels_all(self):
        async def scenario():
            task = asyncio.create_task(asyncio.sleep(60))
            with patch.dict(api_server._watchers, {'s': task}, clear=True):
                await api_server.stop_watchers()
            return task.cancelled()
        self.assertTrue(asyncio.run(scenario()))


class PreferencesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.pref = patch.object(backends, 'PREFERENCES_FILE', Path(self.temp.name) / 'backends.json')
        self.sessions = patch.object(backends, 'SESSIONS_FILE', Path(self.temp.name) / 'sessions.json')
        self.pref.start(); self.sessions.start()
        self.addCleanup(self.pref.stop); self.addCleanup(self.sessions.stop)

    def test_project_switch_persists_and_other_projects_stay_claude(self):
        self.assertEqual(backends.get_backend('/a'), 'claude')
        backends.set_backend('/a', 'codex')
        self.assertEqual(backends.get_backend('/a'), 'codex')
        self.assertEqual(backends.get_backend('/b'), 'claude')
        backends.set_backend('/a', 'claude')
        self.assertEqual(backends.get_backend('/a'), 'claude')
        with self.assertRaises(ValueError): backends.set_backend('/a', 'shell')

    def test_malformed_preferences_fail_closed(self):
        backends.PREFERENCES_FILE.write_text('{')
        with self.assertRaises(ValueError): backends.get_backend('/a')

    def test_saved_codex_resume_and_sandbox(self):
        backends.remember_codex('/a', 'native-thread')
        with patch('src.state.is_trusted', return_value=False):
            args = backends.codex_launch_args('/a')
        self.assertEqual(args[-2:], ['resume', 'native-thread'])
        self.assertIn('read-only', args)
        self.assertNotIn('--dangerously-bypass-approvals-and-sandbox', args)

    def test_new_and_legacy_public_messages(self):
        result = backends.normalize_codex(item('AgentMessage', '你好'))
        self.assertEqual(result['message']['content'][0]['text'], '你好')
        result = backends.normalize_codex(item('UserMessage', '测试'))
        self.assertEqual(result['origin'], {'kind': 'human'})
        legacy = {'type': 'event_msg', 'payload': {'type': 'agent_message', 'message': 'old'}}
        self.assertEqual(backends.normalize_codex(legacy)['message']['content'][0]['text'], 'old')

    def test_completed_codex_command_is_not_reported_as_active(self):
        event = {'type': 'event_msg', 'payload': {'type': 'item_completed', 'item': {
            'type': 'CommandExecution', 'id': 'exec-1', 'command': ['/bin/bash', '-lc', 'sed -n 1p file']}}}
        block = backends.normalize_codex(event)['message']['content'][0]
        self.assertTrue(block['completed'])
        self.assertEqual(block['id'], 'exec-1')

    def test_internal_and_duplicate_records_are_not_published(self):
        for ev in [item('Reasoning', 'private'), item('DeveloperMessage', 'private'),
                   {'type': 'world_state', 'payload': {'state': 'private'}},
                   {'type': 'response_item', 'payload': {'type': 'message', 'role': 'assistant', 'content': 'duplicate'}}]:
            self.assertIsNone(backends.normalize_codex(ev))

    def test_codex_async_question_parser(self):
        event = {'type': 'response_item', 'payload': {
            'type': 'function_call', 'name': 'request_user_input_async',
            'id': 'fc-1', 'call_id': 'call-1',
            'arguments': json.dumps({'questions': [{
                'title': '白名单是否提交？',
                'options': ['已提交', '尚未提交', '不确定'],
            }]}, ensure_ascii=False),
        }}
        self.assertEqual(backends.codex_async_question(event), {
            'id': 'call-1',
            'questions': [{'title': '白名单是否提交？',
                           'options': ['已提交', '尚未提交', '不确定']}],
        })
        event['payload']['arguments'] = '{'
        self.assertIsNone(backends.codex_async_question(event))


class AsyncTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.patches = [patch.object(backends, 'PREFERENCES_FILE', Path(self.temp.name) / 'backends.json'),
                        patch.object(cli_delivery, 'DB', Path(self.temp.name) / 'delivery.sqlite3'),
                        patch.object(backends, 'SESSIONS_FILE', Path(self.temp.name) / 'sessions.json'),
                        patch.object(api_server, '_bot', SimpleNamespace(send_message=AsyncMock())),
                        patch.object(api_server, 'terminal_sessions', {}),
                        patch.object(api_server, '_watchers', {}),
                        patch.object(api_server, '_event_replay', defaultdict(lambda: deque(maxlen=200))),
                        patch('src.model_prefs.PREFS_FILE', Path(self.temp.name) / 'prefs.json'),
                        patch('src.model_prefs.codex_models', return_value=[])]
        for p in self.patches: p.start(); self.addCleanup(p.stop)

    async def test_actual_rollout_bound_by_pid_and_cwd(self):
        path = Path(self.temp.name) / 'rollout-test.jsonl'
        path.write_text(json.dumps({'type': 'session_meta', 'payload': {'id': 'right', 'cwd': '/a'}}) + '\n')
        with patch.object(backends, 'pane_processes', AsyncMock(return_value=['123'])), \
             patch.object(backends, 'command', AsyncMock(return_value='n' + str(path))):
            self.assertEqual(await backends.codex_transcript('%2', '/a'), ('right', str(path)))
            self.assertIsNone(await backends.codex_transcript('%2', '/wrong'))

    async def test_rollout_ignores_previous_session_still_open_for_reading(self):
        old, new = [Path(self.temp.name) / f'rollout-{name}.jsonl' for name in ('old', 'new')]
        for path, sid in ((old, 'old'), (new, 'new')):
            path.write_text(json.dumps({'type': 'session_meta', 'payload': {'id': sid, 'cwd': '/a'}}) + '\n')
        files = f'f10\nar\nn{old}\nf20\nau\nn{new}'
        with patch.object(backends, 'pane_processes', AsyncMock(return_value=['123'])), \
             patch.object(backends, 'command', AsyncMock(return_value=files)):
            self.assertEqual(await backends.codex_transcript('%2', '/a'), ('new', str(new)))

    async def test_multiple_writable_main_rollouts_are_ambiguous(self):
        paths = [Path(self.temp.name) / f'rollout-{name}.jsonl' for name in ('one', 'two')]
        for path in paths:
            path.write_text(json.dumps({'type': 'session_meta', 'payload': {'id': path.stem, 'cwd': '/a'}}) + '\n')
        files = '\n'.join(f'f{index}\naw\nn{path}' for index, path in enumerate(paths, 10))
        with patch.object(backends, 'pane_processes', AsyncMock(return_value=['123'])), \
             patch.object(backends, 'command', AsyncMock(return_value=files)):
            self.assertIsNone(await backends.codex_transcript('%2', '/a'))

    async def test_clear_preserves_old_fd_but_resolves_only_successor(self):
        old, new = (Path(self.temp.name) / f'rollout-{sid}.jsonl' for sid in ('old', 'new'))
        for path, sid in ((old, 'old'), (new, 'new')):
            path.write_text(json.dumps({'type': 'session_meta', 'payload': {'id': sid, 'cwd': '/a'}}) + '\n')
        old_fd = f'f10\nau\nn{old}'
        new_fd = f'\nf20\nau\nn{new}'
        with patch.object(backends, 'pane_processes', AsyncMock(return_value=['123'])), \
             patch.object(backends, 'command', AsyncMock(side_effect=['123 old', old_fd, '123 old', old_fd + new_fd])):
            self.assertIsNone(await backends.codex_transcript('%2', '/a'))
            self.assertEqual(await backends.codex_transcript('%2', '/a'), ('new', str(new)))

    async def test_partial_utf8_line_and_duplicate_message_sent_once(self):
        cwd = self.temp.name; backends.set_backend(cwd, 'codex')
        api_server.terminal_sessions['sid'] = {'cwd': cwd, 'backend': 'codex'}
        path = Path(cwd) / 'rollout.jsonl'; path.write_bytes(b'')
        task = asyncio.create_task(api_server._watch_transcript('sid', str(path), 12, 34, start_pos=0))
        data = (json.dumps(item('AgentMessage', '你好，回归验证'), ensure_ascii=False) + '\n').encode()
        split = data.index('你'.encode()) + 1
        path.write_bytes(data[:split])
        await asyncio.sleep(.6)
        api_server._bot.send_message.assert_not_awaited()
        with path.open('ab') as f: f.write(data[split:] + data)
        await asyncio.sleep(.65)
        task.cancel(); await task
        self.assertEqual(api_server._bot.send_message.await_count, 1)
        self.assertIn('你好', api_server._bot.send_message.call_args.kwargs['text'])
        self.assertEqual(len(api_server._event_replay['sid']), 1)

    async def test_completed_cli_reply_is_not_repeated_as_a_disappearing_draft(self):
        from src.telegram_ui import PENDING_TEXT, PrivateDrafts
        presenter = PrivateDrafts()
        api_server._bot.send_message_draft = AsyncMock()
        cwd = self.temp.name; backends.set_backend(cwd, 'codex')
        api_server.terminal_sessions['sid'] = {'cwd': cwd, 'backend': 'codex'}
        path = Path(cwd) / 'rollout.jsonl'
        text = '这是一条完整的正式答复'
        path.write_text(json.dumps(item('AgentMessage', text), ensure_ascii=False) + '\n')
        with patch('src.telegram_ui.drafts', presenter):
            presenter.begin(api_server._bot, 34, 12)
            await asyncio.sleep(0)
            task = asyncio.create_task(api_server._watch_transcript('sid', str(path), 12, 34, start_pos=0))
            try:
                for _ in range(30):
                    if api_server._bot.send_message.await_count:
                        break
                    await asyncio.sleep(.05)
                api_server._bot.send_message.assert_awaited_once()
                self.assertIn(text, api_server._bot.send_message.call_args.kwargs['text'])
                self.assertTrue(api_server._bot.send_message_draft.await_count)
                self.assertTrue(all(call.kwargs['text'] == PENDING_TEXT
                                    for call in api_server._bot.send_message_draft.await_args_list))
                self.assertNotIn(12, presenter.turns)
            finally:
                task.cancel()
                await task
                await presenter.close()

    async def test_codex_async_question_becomes_buttons_and_answer_message(self):
        cwd = self.temp.name; backends.set_backend(cwd, 'codex')
        api_server.terminal_sessions['sid'] = {'cwd': cwd, 'backend': 'codex', 'tmux_pane': '%9'}
        api_server._bot.send_message.return_value = SimpleNamespace(message_id=71)
        call_id = 'call-question-1'
        question = {'type': 'response_item', 'payload': {
            'type': 'function_call', 'name': 'request_user_input_async',
            'call_id': call_id,
            'arguments': json.dumps({'questions': [{
                'title': '白名单是否提交？',
                'options': ['已提交', '尚未提交', '不确定'],
            }]}, ensure_ascii=False),
        }}
        duplicate = item('AgentMessage', '白名单是否提交？\n- 已提交\n- 尚未提交\n- 不确定', call_id)
        path = Path(cwd) / 'rollout-question.jsonl'
        path.write_text(json.dumps(question, ensure_ascii=False) + '\n' +
                        json.dumps(duplicate, ensure_ascii=False) + '\n')
        with patch.object(api_server, 'broadcast_event'), \
             patch('src.bot._inject_tmux', new=AsyncMock()) as inject, \
             patch.dict(api_server._pending_menus, {}, clear=True), \
             patch.dict(api_server._pending_tg_inputs, {}, clear=True):
            task = asyncio.create_task(api_server._watch_transcript(
                'sid', str(path), 12, 34, start_pos=0))
            try:
                for _ in range(30):
                    if api_server._pending_menus:
                        break
                    await asyncio.sleep(.05)
                self.assertEqual(api_server._bot.send_message.await_count, 1)
                kwargs = api_server._bot.send_message.call_args.kwargs
                self.assertIn('白名单是否提交', kwargs['text'])
                self.assertIsNotNone(kwargs['reply_markup'])
                token = next(iter(api_server._pending_menus))
                self.assertEqual(await api_server.handle_menu_select(token, 0, 1), 'submitted')
                inject.assert_awaited_once_with('%9', '尚未提交')
                self.assertEqual(api_server._pending_tg_inputs, {12: ['尚未提交']})
            finally:
                task.cancel()
                await task

    async def test_restart_recovers_only_current_queued_codex_question(self):
        cwd = self.temp.name; backends.set_backend(cwd, 'codex')
        api_server.terminal_sessions['sid'] = {'cwd': cwd, 'backend': 'codex', 'tmux_pane': '%9'}
        api_server._bot.send_message.return_value = SimpleNamespace(message_id=72)

        def question(call_id, title):
            return {'type': 'response_item', 'payload': {
                'type': 'function_call', 'name': 'request_user_input_async',
                'call_id': call_id,
                'arguments': json.dumps({'questions': [{
                    'title': title, 'options': ['是', '否'],
                }]}, ensure_ascii=False),
            }}

        path = Path(cwd) / 'rollout-recover.jsonl'
        path.write_text(json.dumps(question('old-call', '旧问题'), ensure_ascii=False) + '\n' +
                        json.dumps(question('current-call', '当前问题'), ensure_ascii=False) + '\n')
        screen = '• Queued follow-up inputs\n  ? 1 question\n    shift+← to answer\n'
        with patch.object(backends, 'command', AsyncMock(return_value=screen)), \
             patch.dict(api_server._pending_menus, {}, clear=True):
            recovered = await api_server._recover_codex_async_menus(
                path, 'sid', '%9', 34, 12)
            self.assertEqual(recovered, {'current-call'})
            self.assertEqual(len(api_server._pending_menus), 1)
            menu = next(iter(api_server._pending_menus.values()))
            self.assertEqual(menu['questions'][0]['question'], '当前问题')
            self.assertEqual(menu['submit_mode'], 'message')

    async def test_restart_skips_history_and_switch_stops_output(self):
        cwd = self.temp.name; backends.set_backend(cwd, 'codex')
        api_server.terminal_sessions['sid'] = {'cwd': cwd, 'backend': 'codex'}
        path = Path(cwd) / 'rollout.jsonl'
        path.write_text(json.dumps(item('AgentMessage', 'old')) + '\n')
        task = asyncio.create_task(api_server._watch_transcript('sid', str(path), 12, 34))
        await asyncio.sleep(.55)
        api_server._bot.send_message.assert_not_awaited()
        backends.set_backend(cwd, 'claude')
        with path.open('a') as f: f.write(json.dumps(item('AgentMessage', 'inactive')) + '\n')
        await asyncio.wait_for(task, 2)
        api_server._bot.send_message.assert_not_awaited()

    async def test_resuming_rollout_reads_only_bytes_after_input_snapshot(self):
        await self._check_registration_snapshot(existing=True)

    async def test_genuinely_new_rollout_keeps_first_reply(self):
        await self._check_registration_snapshot(existing=False)

    async def _check_registration_snapshot(self, existing):
        cwd = self.temp.name
        backends.set_backend(cwd, 'codex')
        root = Path(cwd) / 'sessions'; root.mkdir()
        path = root / 'rollout-test.jsonl'
        old = json.dumps(item('AgentMessage', 'yesterday', 'old')) + '\n'
        if existing:
            path.write_text(old)
        with patch('src.projects.codex_sessions_dir', return_value=root):
            offsets = backends.codex_transcript_offsets()
        with path.open('a') as f:
            f.write(json.dumps(item('AgentMessage', 'new reply', 'new')) + '\n')
        with patch.object(api_server.config, 'CHAT_ID', 34), \
             patch.object(api_server.projects, 'get_topic', return_value=206), \
             patch.object(backends, 'pane_processes', AsyncMock(return_value=['123'])), \
             patch.object(backends, 'codex_transcript', AsyncMock(return_value=('sid', str(path)))), \
             patch.object(backends, 'command', AsyncMock(return_value='full')):
            self.assertTrue(await api_server.register_pane_watcher('%33', cwd, start_offsets=offsets))
            task = api_server._watchers['sid']
            try:
                for _ in range(30):
                    if api_server._bot.send_message.await_count:
                        break
                    await asyncio.sleep(.05)
                api_server._bot.send_message.assert_awaited_once()
                self.assertIn('new reply', api_server._bot.send_message.call_args.kwargs['text'])
                self.assertNotIn('yesterday', api_server._bot.send_message.call_args.kwargs['text'])
            finally:
                task.cancel()
                await task

    async def test_missing_open_rollout_captures_offsets_before_injection(self):
        cwd = self.temp.name; backends.set_backend(cwd, 'codex')
        message = SimpleNamespace(
            message_thread_id=206, chat_id=34, chat=SimpleNamespace(type='supergroup'),
            text='new input', caption=None, photo=None, document=None, video=None,
            audio=None, voice=None, sticker=None, reply_to_message=None,
            message_id=100, reply_text=AsyncMock())
        update = SimpleNamespace(message=message, effective_user=SimpleNamespace(id=77))
        order = []
        def snapshot():
            order.append('snapshot'); return {'/old-rollout': 1234}
        def expect(pane, cwd, offsets):
            order.append('persist')
            self.assertEqual(offsets, {'/old-rollout': 1234})
            self.assertEqual(cli_delivery.latest(34, 206)['state'], 'prepared')
        async def inject(*args, before_enter, verify_codex):
            order.append('inject')
            before_enter()
        with patch.object(bot, 'auth_check', return_value=True), \
             patch.object(bot.config, 'CHAT_ID', 34), \
             patch.object(bot.projects, 'get_path', return_value=cwd), \
             patch.object(bot, '_find_pane_for_project', AsyncMock(return_value='%33')), \
             patch.object(bot, '_capture_pane', AsyncMock(return_value='› Ask Codex to do anything')), \
             patch.object(backends, 'codex_transcript', AsyncMock(return_value=None)), \
             patch.object(backends, 'codex_transcript_offsets', side_effect=snapshot), \
             patch.object(bot, '_inject_tmux', side_effect=inject), \
             patch.object(bot, 'start_typing'), \
             patch.object(api_server, 'mark_tg_input'), \
             patch.object(api_server, 'mark_tg_reply_target'), \
             patch.object(api_server, 'expect_pane_watcher', side_effect=expect), \
             patch.object(api_server, 'register_pane_watcher', AsyncMock(return_value=True)) as register:
            await bot._handle_message(update, SimpleNamespace(bot=object()))
            await bot._handle_message(update, SimpleNamespace(bot=object()))
        self.assertEqual(order, ['snapshot', 'persist', 'inject', 'snapshot'])
        self.assertEqual(cli_delivery.latest(34, 206)['state'], 'submitted')
        register.assert_not_awaited()

    async def test_stale_claude_hook_ignored_after_switch(self):
        cwd = self.temp.name; backends.set_backend(cwd, 'codex')
        request = SimpleNamespace(json=AsyncMock(return_value={'cwd': cwd, 'session_id': 'old', 'tmux_pane': '%3'}))
        with patch.object(api_server.config, 'CHAT_ID', 123), patch.object(api_server.projects, 'get_topic', return_value=1):
            response = await api_server.handle_session_start(request)
        self.assertIn('inactive backend', response.text)
        self.assertFalse(api_server.terminal_sessions)

    async def test_injection_failure_does_not_send_enter(self):
        with patch.object(backends, 'command', AsyncMock(side_effect=RuntimeError('missing pane'))) as command:
            with self.assertRaises(RuntimeError): await bot._inject_tmux('%2', 'hello')
            self.assertEqual(command.await_count, 1)
            self.assertNotIn('Enter', command.call_args.args)

    async def test_model_command_authorization(self):
        update = SimpleNamespace(effective_user=SimpleNamespace(id=77))
        with patch.object(bot, 'auth_check', return_value=False), patch.object(backends, 'set_backend') as set_backend:
            await bot.cmd_model(update, SimpleNamespace(args=['codex']))
            set_backend.assert_not_called()

    async def test_switch_leaves_idle_old_pane_untouched_and_attaches_selected_backend(self):
        cwd = self.temp.name
        message = SimpleNamespace(message_thread_id=12, chat_id=34, reply_text=AsyncMock())
        update = SimpleNamespace(effective_user=SimpleNamespace(id=77), message=message)
        with patch.object(bot, 'auth_check', return_value=True), \
             patch.object(bot, '_update_cwd', return_value=cwd), \
             patch.object(bot, '_find_pane_for_project', AsyncMock(side_effect=['%old', '%new'])), \
             patch.object(bot, '_capture_pane', AsyncMock(return_value='❯ ')), \
             patch.object(backends, 'command', AsyncMock()) as command, \
             patch.object(api_server, 'register_pane_watcher', AsyncMock(return_value=True)) as register:
            await bot.cmd_model(update, SimpleNamespace(args=['gpt']))
        self.assertEqual(backends.get_backend(cwd), 'codex')
        command.assert_not_awaited()
        register.assert_awaited_once_with('%new', cwd)
        self.assertIn('（Codex）', message.reply_text.call_args.args[0])

    async def test_web_rejects_inactive_backend(self):
        cwd = self.temp.name; backends.set_backend(cwd, 'codex')
        api_server.terminal_sessions['old'] = {'cwd': cwd, 'backend': 'claude', 'tmux_pane': '%3'}
        request = SimpleNamespace(match_info={'id': 'old'})
        result = await api_server.handle_session_input(request)
        self.assertEqual(result.status, 409)


if __name__ == '__main__': unittest.main()
