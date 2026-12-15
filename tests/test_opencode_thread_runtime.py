import asyncio
import copy
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from src.opencode.client import OpenCodeError
from src.opencode.thread_runtime import ThreadRuntime
from src.opencode.thread_store import ThreadStore


class FakeBrain:
    text = 'original external brain'
    writes = True

    async def read(self, spec):
        return self.text

    async def write(self, spec, text):
        if self.writes:
            self.text = text


class Native:
    def __init__(self, directory, brain):
        self.brain = brain
        self.sessions = {'ses_old': {'id': 'ses_old', 'title': 'Project', 'location': {'directory': directory},
                         'model': {'providerID': 'yard', 'id': 'gpt'}, 'agent': 'build',
                         'permissions': [{'action': '*', 'resource': '*', 'effect': 'allow'}], 'time': {}}}
        self.messages = {'ses_old': [{'id': 'msg_original', 'type': 'user', 'text': 'continue my work', 'time': {'created': 1}}]}
        self.entries = {}
        self.calls = []
        self.ready_fails = False
        self.handoff_writes = True
        self.archive_fails = False
        self.user_prompts = []
        self.running_jobs = []
        self.continue_work = False
        self.interrupt = AsyncMock()

    async def session(self, sid):
        if sid not in self.sessions:
            raise OpenCodeError(404, 'not found')
        return copy.deepcopy(self.sessions[sid])

    async def request(self, method, path, *, body=None, params=None, timeout=None):
        self.calls.append((method, path, copy.deepcopy(body)))
        if method == 'POST' and path == '/api/session':
            self.sessions.setdefault(body['id'], {**copy.deepcopy(body), 'time': {}})
            self.messages.setdefault(body['id'], [])
            return {'data': self.sessions[body['id']]}
        if path == '/api/experimental/job':
            return {'data': self.running_jobs}
        sid = re.search(r'/session/(ses_[^/]+)', path)[1]
        if sid not in self.sessions:
            raise OpenCodeError(404, 'not found')
        if path.endswith('/message'):
            rows = self.messages[sid]
            if (params or {}).get('type'):
                rows = [m for m in rows if m['type'] == params['type']]
            if (params or {}).get('order') == 'desc':
                rows = list(reversed(rows))
            return {'data': copy.deepcopy(rows), 'cursor': {}}
        if path.endswith('/inbox'):
            return {'data': []}
        if path.endswith('/generate'):
            if 'CA_HANDOFF:' in body['prompt']:
                marker = re.search(r'CA_HANDOFF:[a-f0-9]+', body['prompt'])[0]
                state = ':CONTINUE' if self.continue_work else ':IDLE'
                text = marker + state + '\n## Current objective\n' + 'Preserve the acceptance objective and all user constraints. ' * 3
                return {'data': {'text': text}}
            return {'data': {'text': 'not ready' if self.ready_fails else body['prompt'].split('replying exactly: ')[1]}}
        if method == 'POST' and path.endswith(('/model', '/agent')):
            self.sessions[sid].update(copy.deepcopy(body))
            return None
        if '/instructions/entries/' in path:
            self.entries[sid] = body['value']
            return None
        if method == 'PATCH':
            if body.get('archived') and sid == 'ses_old' and self.archive_fails:
                raise ConnectionError('archive transport failed')
            self.sessions[sid].update(copy.deepcopy(body))
            return None
        if path.endswith('/prompt'):
            if any(m['id'] == body['id'] for m in self.messages[sid]):
                return {'data': body}
            self.messages[sid].append({'id': body['id'], 'type': 'user', 'text': body['text'], 'time': {'created': 2}})
            if body['id'].startswith('msg_ca_handoff_'):
                marker = re.search(r'CA_HANDOFF:[a-f0-9]+', body['text'])[0]
                if self.handoff_writes:
                    self.brain.text = '## Current objective\n' + marker + '\nUser work remains saved.'
                reply = marker + ':IDLE'
            elif body['id'].startswith('msg_ca_ready_'):
                reply = 'not ready' if self.ready_fails else body['text'].split('replying exactly: ')[1]
            elif body['id'].startswith('msg_ca_archive_'):
                reply = '本会话已归档，请到最新会话继续交谈。'
            else:
                self.user_prompts.append((sid, body['id'], body['text']))
                reply = 'done'
            self.messages[sid].append({'id': 'msg_reply_' + body['id'], 'type': 'assistant',
                                       'content': [{'type': 'text', 'text': reply}], 'time': {'created': 3, 'completed': 4}})
            return {'data': body}
        raise AssertionError((method, path, body))


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = ThreadStore(Path(self.temp.name) / 'state.db')
        self.brain = FakeBrain()
        self.native = Native(self.temp.name, self.brain)
        self.thread = self.store.register(self.native.sessions['ses_old'], {'path': '/project/recon/PROGRESS.md'})
        self.runtime = ThreadRuntime(self.native, self.store, brain=self.brain, prompt_timeout=1)

    async def asyncTearDown(self):
        await self.runtime.close()
        self.store.close()
        self.temp.cleanup()

    async def rotate(self):
        rotation = self.store.request_rotation(self.thread['id'])
        with patch('src.opencode.thread_runtime.asyncio.sleep', new=AsyncMock()):
            await self.runtime.step(self.thread['id'])
        return rotation

    async def test_successor_is_verified_before_atomic_cutover_and_old_archive(self):
        rot = await self.rotate()
        current = self.store.resolve('ses_old')
        self.assertEqual(current['canonical_sid'], 'ses_old')
        self.assertEqual(current['active_sid'], rot['new_sid'])
        self.assertIsNone(self.store.rotation(self.thread['id']))
        self.assertTrue(self.native.sessions['ses_old']['archived'])
        self.assertEqual(self.native.sessions[rot['new_sid']]['permissions'],
                         [{'action': '*', 'resource': '*', 'effect': 'allow'}])
        self.assertIn('only direct', self.native.entries['ses_old'])
        old_notice = self.native.messages['ses_old'][-1]['content'][0]['text']
        self.assertIn('本会话已归档', old_notice)
        self.assertNotIn('CA_READY', json.dumps(self.native.messages[rot['new_sid']]))

    async def test_failed_readiness_preserves_old_session_and_delivers_queued_user_input_there(self):
        self.native.ready_fails = True
        rot = self.store.request_rotation(self.thread['id'])
        original = self.native.request
        async def interleave(method, path, **kwargs):
            if path == '/api/session' and method == 'POST':
                self.store.enqueue(self.thread, {'id': 'msg_during', 'text': 'user sent during handoff'})
            return await original(method, path, **kwargs)
        self.native.request = interleave
        with patch('src.opencode.thread_runtime.asyncio.sleep', new=AsyncMock()):
            await self.runtime.step(self.thread['id'])
        self.assertEqual(self.store.resolve('ses_old')['active_sid'], 'ses_old')
        self.assertFalse(self.native.sessions['ses_old'].get('archived', False))
        self.assertEqual(len(self.store.inputs(self.thread['id'])), 1)
        await self.runtime.step(self.thread['id'])
        self.assertEqual(self.native.user_prompts, [('ses_old', 'msg_during', 'user sent during handoff')])

    async def test_missing_external_brain_proof_never_creates_successor(self):
        self.brain.writes = False
        await self.rotate()
        self.assertEqual(list(self.native.sessions), ['ses_old'])
        self.assertEqual(self.store.resolve('ses_old')['active_sid'], 'ses_old')

    async def test_input_arriving_during_preparation_uses_successor_once(self):
        original = self.native.request
        async def interleave(method, path, **kwargs):
            if method == 'POST' and path == '/api/session':
                self.store.enqueue(self.thread, {'id': 'msg_during', 'text': 'latest user input'})
            return await original(method, path, **kwargs)
        self.native.request = interleave
        rot = await self.rotate()
        await self.runtime.step(self.thread['id'])
        await self.runtime.step(self.thread['id'])
        self.assertEqual(self.native.user_prompts, [(rot['new_sid'], 'msg_during', 'latest user input')])

    async def test_cleanup_failure_cannot_roll_back_a_live_successor(self):
        self.native.archive_fails = True
        rot = await self.rotate()
        self.assertEqual(self.store.resolve('ses_old')['active_sid'], rot['new_sid'])
        self.assertEqual(self.store.rotation(self.thread['id'])['phase'], 'cleanup')
        self.store.enqueue(self.thread, {'id': 'msg_after', 'text': 'keep working'})
        await self.runtime.step(self.thread['id'])
        self.assertEqual(self.native.user_prompts[-1][0], rot['new_sid'])

    async def test_busy_session_is_not_interrupted_for_rotation(self):
        self.native.sessions['ses_old']['time'] = {'busy': 2, 'idle': 1}
        await self.rotate()
        self.assertEqual(self.store.rotation(self.thread['id'])['phase'], 'pending')
        self.native.interrupt.assert_not_awaited()
        self.assertEqual(list(self.native.sessions), ['ses_old'])

    async def test_background_subagents_and_jobs_finish_before_rotation(self):
        self.native.running_jobs = [{'id': 'job_a', 'kind': 'subagent', 'status': 'running'}]
        await self.rotate()
        self.assertEqual(self.store.rotation(self.thread['id'])['phase'], 'pending')
        self.native.interrupt.assert_not_awaited()

    async def test_stop_cancels_uncertain_assigned_inputs_instead_of_resending_them(self):
        self.store.enqueue(self.thread, {'id': 'msg_uncertain', 'text': 'do work'})
        self.store.target('msg_uncertain', 'ses_old')
        await self.runtime.abort(self.thread['id'])
        await self.runtime.step(self.thread['id'])
        self.assertEqual(self.native.user_prompts, [])
        self.assertEqual(self.store.inputs(self.thread['id']), [])

    async def test_restarting_after_ready_prompt_does_not_send_a_second_checkpoint(self):
        rot = self.store.request_rotation(self.thread['id'])
        original = self.store.cutover
        def crash(rotation, **kwargs):
            raise asyncio.CancelledError()
        self.store.cutover = crash
        with patch('src.opencode.thread_runtime.asyncio.sleep', new=AsyncMock()), self.assertRaises(asyncio.CancelledError):
            await self.runtime.step(self.thread['id'])
        self.assertEqual(self.store.rotation(self.thread['id'])['phase'], 'bootstrap')
        self.store.cutover = original
        with patch('src.opencode.thread_runtime.asyncio.sleep', new=AsyncMock()):
            await self.runtime.step(self.thread['id'])
        actual = [c for c in self.native.calls if c[1] == f"/api/session/{rot['new_sid']}/generate"]
        self.assertEqual(len(actual), 1)
        self.assertEqual(self.store.resolve('ses_old')['active_sid'], rot['new_sid'])

    async def test_user_input_is_delivered_while_predecessor_cleanup_is_slow(self):
        cleanup_started, release = asyncio.Event(), asyncio.Event()
        original = self.native.request
        async def slow_cleanup(method, path, **kwargs):
            if method == 'PUT' and '/ses_old/instructions/' in path:
                cleanup_started.set()
                await release.wait()
            return await original(method, path, **kwargs)
        self.native.request = slow_cleanup
        rot = self.store.request_rotation(self.thread['id'])
        task = asyncio.create_task(self.runtime.step(self.thread['id']))
        await asyncio.wait_for(cleanup_started.wait(), 1)
        self.store.enqueue(self.thread, {'id': 'msg_while_cleanup', 'text': 'continue now'})
        await asyncio.wait_for(self.runtime.deliver_safely(self.thread), 1)
        self.assertEqual(self.native.user_prompts, [(rot['new_sid'], 'msg_while_cleanup', 'continue now')])
        release.set()
        await task

    async def test_background_delivery_does_not_send_into_preparing_generation(self):
        self.store.request_rotation(self.thread['id'])
        rot = self.store.rotation(self.thread['id'])
        self.store.phase(rot['id'], 'handoff')
        self.store.enqueue(self.thread, {'id': 'msg_wait', 'text': 'hold this input'})
        await self.runtime.deliver_safely(self.thread)
        self.assertEqual(self.native.user_prompts, [])
        self.assertEqual(len(self.store.inputs(self.thread['id'])), 1)

    async def test_automatic_rotation_recovers_after_repeated_temporary_brain_outages(self):
        self.store.observe_compactions('ses_old', ['compaction1', 'compaction2', 'compaction3'])
        self.brain.writes = False
        with patch('src.opencode.thread_runtime.asyncio.sleep', new=AsyncMock()):
            for _ in range(3):
                with self.store.db:
                    self.store.db.execute('UPDATE logical_threads SET retry_at=0')
                await self.runtime.step(self.thread['id'])
            self.assertEqual(self.store.by_id(self.thread['id'])['failures'], 3)
            self.brain.writes = True
            with self.store.db:
                self.store.db.execute('UPDATE logical_threads SET retry_at=0')
            await self.runtime.step(self.thread['id'])
        current = self.store.by_id(self.thread['id'])
        self.assertNotEqual(current['active_sid'], 'ses_old')
        self.assertEqual(current['failures'], 0)

    async def test_unfinished_work_continues_once_when_no_new_user_input_arrives(self):
        self.native.continue_work = True
        rotation = await self.rotate()
        self.assertEqual(len(self.store.inputs(self.thread['id'])), 1)
        await self.runtime.step(self.thread['id'])
        await self.runtime.step(self.thread['id'])
        self.assertEqual(len(self.native.user_prompts), 1)
        self.assertEqual(self.native.user_prompts[0][0], rotation['new_sid'])
        self.assertTrue(self.native.user_prompts[0][1].startswith('msg_ca_continue_'))

    async def test_delivered_user_input_supersedes_old_automatic_continuation(self):
        self.native.continue_work = True
        reached, release = asyncio.Event(), asyncio.Event()
        original = self.native.request
        async def slow_cleanup(method, path, **kwargs):
            if method == 'PUT' and '/ses_old/instructions/' in path:
                reached.set()
                await release.wait()
            return await original(method, path, **kwargs)
        self.native.request = slow_cleanup
        self.store.request_rotation(self.thread['id'])
        task = asyncio.create_task(self.runtime.step(self.thread['id']))
        await asyncio.wait_for(reached.wait(), 1)
        self.store.enqueue(self.thread, {'id': 'msg_new_direction', 'text': 'change direction'})
        await self.runtime.drain(self.thread)
        self.assertEqual(self.store.inputs(self.thread['id']), [])
        release.set()
        await task
        self.assertEqual(self.store.inputs(self.thread['id']), [])
        self.assertEqual(len(self.native.user_prompts), 1)

    async def test_stop_during_cleanup_cannot_restart_old_work_on_the_next_tick(self):
        self.native.continue_work = True
        reached, release = asyncio.Event(), asyncio.Event()
        original = self.native.request
        async def slow_cleanup(method, path, **kwargs):
            if method == 'PUT' and '/ses_old/instructions/' in path:
                reached.set()
                await release.wait()
            return await original(method, path, **kwargs)
        self.native.request = slow_cleanup
        self.store.request_rotation(self.thread['id'])
        self.runtime.tasks[self.thread['id']] = asyncio.create_task(self.runtime.step(self.thread['id']))
        await asyncio.wait_for(reached.wait(), 1)
        await self.runtime.abort(self.thread['id'])
        release.set()
        await self.runtime.step(self.thread['id'])
        self.assertEqual(self.store.inputs(self.thread['id']), [])
        self.assertEqual(self.native.user_prompts, [])
