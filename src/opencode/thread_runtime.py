"""Recoverable external-brain handoff and native-session rotation coordinator."""
from __future__ import annotations

import asyncio
from contextlib import suppress
import hashlib
import json
import logging
from pathlib import Path
import time

from .client import OpenCodeError

log = logging.getLogger(__name__)
CHECKPOINT_KEY = 'code-anywhere-thread'
DENY_TOOLS = [{'action': '*', 'resource': '*', 'effect': 'deny'}]


class Brain:
    async def read(self, spec):
        if spec.get('node_config'):
            from src.node_agent.proxy import NodeConnection
            connection = NodeConnection(spec['node_config'])
            try:
                result = await connection.call('fs.read', {'path': spec['path']})
                if result.get('encoding') != 'utf8':
                    raise ValueError('External brain must be UTF-8')
                text = result['content']
            finally:
                await connection.close()
        else:
            path = Path(spec['path'])
            if path.stat().st_size > 64 * 1024:
                raise ValueError('External brain checkpoint exceeds 64 KiB')
            text = path.read_text()
        if not text.strip() or len(text.encode()) > 64 * 1024:
            raise ValueError('External brain checkpoint is empty or too large')
        return text


def busy(info):
    times = info.get('time', {})
    return times.get('busy', 0) > times.get('idle', 0)


class ThreadRuntime:
    def __init__(self, client, store, *, brain=None, tick=2.0, prompt_timeout=300):
        self.client, self.store = client, store
        self.brain = brain or Brain()
        self.tick, self.prompt_timeout = tick, prompt_timeout
        self.wake = asyncio.Event()
        self.tasks = {}
        self.locks = {}
        self.task = None

    async def start(self):
        self.task = asyncio.create_task(self.run(), name='ca:thread-coordinator')

    async def close(self):
        if self.task:
            self.task.cancel()
        for task in self.tasks.values():
            task.cancel()
        await asyncio.gather(*[t for t in [self.task, *self.tasks.values()] if t], return_exceptions=True)

    async def run(self):
        while True:
            self.wake.clear()
            for thread in self.store.all():
                task = self.tasks.get(thread['id'])
                if not task or task.done():
                    self.tasks[thread['id']] = asyncio.create_task(self.step(thread['id']))
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=self.tick)
            except asyncio.TimeoutError:
                pass

    async def compactions(self, sid, *, baseline=False):
        page = await self.client.request('GET', f'/api/session/{sid}/message',
                                         params={'type': 'compaction', 'order': 'desc', 'limit': '200'})
        self.store.observe_compactions(sid, [m['id'] for m in page['data'] if m.get('status') == 'completed'], baseline=baseline)

    async def drain(self, thread):
        for item in self.store.inputs(thread['id']):
            target = self.store.target(item['id'], thread['active_sid'])
            await self.client.request('POST', f'/api/session/{target}/prompt', body=json.loads(item['payload']))
            self.store.delivered(item['id'])

    async def step(self, tid):
        async with self.locks.setdefault(tid, asyncio.Lock()):
            rotation = self.store.rotation(tid)
            try:
                thread = self.store.by_id(tid)
                if not rotation or rotation['phase'] in {'pending', 'cleanup'}:
                    await self.drain(thread)
                if not rotation:
                    await self.compactions(thread['active_sid'])
                    thread = self.store.by_id(tid)
                    if (thread['rotate_after'] > 0 and thread['compactions'] >= thread['rotate_after']
                            and thread['retry_at'] <= time.time() and thread['failures'] < 3):
                        rotation = self.store.request_rotation(tid)
                if not rotation or rotation['retry_at'] > time.time():
                    return
                await self.rotate(thread, rotation)
            except asyncio.CancelledError:
                # Keep the saved phase and deterministic message IDs for restart.
                raise
            except Exception as exc:
                log.warning('Thread step failed thread=%s phase=%s error=%s',
                            tid, (rotation or {}).get('phase'), type(exc).__name__)
                current = self.store.rotation(tid)
                if current:
                    now = self.store.by_id(tid)
                    if current['phase'] == 'pending':
                        self.store.phase(current['id'], 'pending', error=type(exc).__name__, retry_at=time.time() + 10)
                    elif now['active_sid'] == current['old_sid']:
                        await self.rollback(current, type(exc).__name__)
                    else:
                        self.store.phase(current['id'], 'cleanup', error=type(exc).__name__, retry_at=time.time() + 10)

    async def rollback(self, rotation, reason):
        for sid in (rotation['old_sid'], rotation['new_sid']):
            with suppress(Exception):
                await self.client.interrupt(sid)
        with suppress(Exception):
            await self.client.request('PATCH', f"/api/session/{rotation['new_sid']}", body={'archived': True})
        self.store.failed(rotation, reason)

    async def abort(self, tid):
        task = self.tasks.get(tid)
        if task and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        rotation = self.store.rotation(tid)
        if rotation and self.store.by_id(tid)['active_sid'] == rotation['old_sid']:
            await self.rollback(rotation, 'UserInterrupted')
        for row in self.store.inputs(tid):
            self.store.cancel_input(row['id'], tid)

    async def internal_prompt(self, sid, text, mid, expected):
        self.store.hide(mid)
        before = await self.client.request('GET', f'/api/session/{sid}/message', params={'order': 'desc', 'limit': '200'})
        existing = {m['id'] for m in before['data']}
        await self.client.request('POST', f'/api/session/{sid}/prompt',
                                  body={'id': mid, 'text': text, 'delivery': 'queue',
                                        'metadata': {'code_anywhere_internal': True}})
        deadline = time.monotonic() + self.prompt_timeout
        while time.monotonic() < deadline:
            await asyncio.sleep(0.5)
            info = await self.client.session(sid)
            if busy(info):
                continue
            page = await self.client.request('GET', f'/api/session/{sid}/message', params={'order': 'desc', 'limit': '200'})
            new = [m for m in page['data'] if m['id'] not in existing or m['id'] == mid]
            self.store.hide(*(m['id'] for m in new))
            # On restart the completed response may already precede this call.
            for message in page['data']:
                if message.get('type') != 'assistant' or not message.get('time', {}).get('completed'):
                    continue
                public = '\n'.join(p.get('text', '') for p in message.get('content', []) if p.get('type') == 'text')
                if expected in public:
                    self.store.hide(message['id'])
                    return public
            inbox = await self.client.request('GET', f'/api/session/{sid}/inbox')
            if not any(m['id'] == mid for m in inbox['data']):
                raise RuntimeError('Checkpoint reply was not confirmed')
        raise TimeoutError('Checkpoint prompt did not complete')

    async def rotate(self, thread, rotation):
        rid, old, new = rotation['id'], rotation['old_sid'], rotation['new_sid']
        data = json.loads(rotation['data'])
        phase = rotation['phase']
        if phase == 'pending':
            info = await self.client.session(old)
            inbox = await self.client.request('GET', f'/api/session/{old}/inbox')
            if busy(info) or inbox['data'] or info.get('time', {}).get('archived'):
                return
            data['settings'] = {k: info[k] for k in ('model', 'agent', 'permissions') if k in info}
            self.store.phase(rid, 'handoff', data=data)
            phase = 'handoff'
        if phase == 'handoff':
            brain = json.loads(thread['brain'])
            marker = 'CA_HANDOFF:' + rid
            reply = await self.internal_prompt(old,
                'This is a controlled context handoff for the same long-lived conversation. '
                'Do not start new project work. Save a concise checkpoint in the authoritative external brain at '
                f"{brain['path']}. Follow this project's local or Node access rules. Create recon/ only inside the "
                'authorized project if missing. Preserve completed work, the current objective, unresolved user input, '
                'constraints and the exact next action. Keep PROGRESS concise and move stable knowledge to wiki. '
                f'Include the exact handoff marker {marker} in that file. '
                f'After the write succeeds reply only {marker}:CONTINUE if authorized work remains, '
                f'or {marker}:IDLE if waiting for a new user request. Do not claim success before writing.',
                'msg_ca_handoff_' + rid, marker)
            checkpoint = await self.brain.read(brain)
            if marker not in checkpoint:
                raise RuntimeError('External brain did not confirm this handoff')
            data.update(checkpoint=checkpoint, digest=hashlib.sha256(checkpoint.encode()).hexdigest(),
                        continue_work=marker + ':CONTINUE' in reply)
            self.store.phase(rid, 'creating', data=data)
            phase = 'creating'
        if phase == 'creating':
            self.store.preparing(rotation)
            body = {'id': new, 'location': {'directory': thread['directory']}, 'title': thread['title'],
                    'permissions': DENY_TOOLS, 'metadata': {'code_anywhere_thread': thread['id'],
                    'code_anywhere_canonical_session': thread['canonical_sid'], 'code_anywhere_predecessor': old}}
            body.update({k: v for k, v in data['settings'].items() if k in {'model', 'agent'}})
            await self.client.request('POST', '/api/session', body=body)
            info = await self.client.session(new)
            if info['id'] != new or info['location']['directory'] != thread['directory']:
                raise RuntimeError('Successor identity/location mismatch')
            await self.client.request('PUT', f'/api/experimental/session/{new}/instructions/entries/{CHECKPOINT_KEY}',
                body={'value': 'This is the current generation of the same long-lived Code Anywhere Thread. '
                      'Project Context is authoritative. Resume from this verified external-brain checkpoint; '
                      'read the project rules and external brain before subsequent work.\n\n' + data['checkpoint']})
            self.store.phase(rid, 'bootstrap', data=data)
            phase = 'bootstrap'
        if phase == 'bootstrap':
            ready = 'CA_READY:' + rid + ':' + data['digest']
            await self.internal_prompt(new,
                'Read the supplied external-brain checkpoint in your session context. This is a readiness check only; '
                'do not run tools, edit files or continue work yet. Confirm you can resume the saved objective and '
                f'constraints by replying exactly: {ready}', 'msg_ca_ready_' + rid, ready)
            # The successor must still be real and idle before restoring tools.
            info = await self.client.session(new)
            if busy(info):
                raise RuntimeError('Successor is not ready')
            old_info = await self.client.session(old)
            if busy(old_info) or (await self.client.request('GET', f'/api/session/{old}/inbox'))['data']:
                raise RuntimeError('Predecessor received unaccounted input')
            await self.client.request('PATCH', f'/api/session/{new}',
                                      body={'permissions': data['settings'].get('permissions', [])})
            self.store.cutover(rotation)
            phase = 'cleanup'
        if phase == 'cleanup':
            canonical = thread['canonical_sid']
            notice = ('This native session has been archived. Continue in the current live conversation '
                      f'{canonical}. It is the same long-lived Thread; do not perform project work here. '
                      'If the user writes here, only direct them to that live conversation.')
            await self.client.request('PUT', f'/api/experimental/session/{old}/instructions/entries/{CHECKPOINT_KEY}',
                                      body={'value': notice})
            await self.client.request('PATCH', f'/api/session/{old}', body={'permissions': DENY_TOOLS})
            await self.internal_prompt(old, notice + '\nReply only: 本会话已归档，请到最新会话继续交谈。 '
                                       f'Live Thread session: {canonical}',
                                       'msg_ca_archive_' + rid, '本会话已归档')
            await self.client.request('PATCH', f'/api/session/{old}',
                                      body={'title': thread['title'] + ' (archived)', 'archived': True})
            if data.get('continue_work') and not self.store.inputs(thread['id']):
                mid = 'msg_ca_continue_' + rid
                self.store.hide(mid)
                self.store.enqueue(self.store.by_id(thread['id']), {'id': mid, 'text':
                    'The previous generation completed its external-brain handoff. Continue the authorized next '
                    'action from the saved checkpoint; do not repeat completed answers or ask for the same approval.'})
            self.store.phase(rid, 'done')
            self.wake.set()
            log.info('Thread rotated thread=%s generation=%s', thread['id'], new)
