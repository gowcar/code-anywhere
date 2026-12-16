"""Recoverable external-brain handoff and native-session rotation coordinator."""
from __future__ import annotations

import asyncio
from contextlib import suppress
import hashlib
import json
import logging
import os
from pathlib import Path
import tempfile
import time

from .client import OpenCodeError
from .thread_store import conversation_url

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

    async def write(self, spec, text):
        if spec.get('node_config'):
            from src.node_agent.proxy import NodeConnection
            connection = NodeConnection(spec['node_config'])
            try:
                await connection.call('fs.write', {'path': spec['path'], 'content': text})
            finally:
                await connection.close()
        else:
            path = Path(spec['path'])
            fd, temporary = tempfile.mkstemp(prefix='.ca-handoff-', dir=path.parent)
            try:
                with os.fdopen(fd, 'w') as output:
                    output.write(text)
                    output.flush()
                    os.fsync(output.fileno())
                os.replace(temporary, path)
                directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            finally:
                with suppress(FileNotFoundError):
                    os.unlink(temporary)


def busy(info):
    times = info.get('time', {})
    return times.get('busy', 0) > times.get('idle', 0)


class ThreadRuntime:
    def __init__(self, client, store, *, brain=None, tick=2.0, prompt_timeout=300, public_url=None, native_sessions=False):
        self.client, self.store = client, store
        self.brain = brain or Brain()
        self.tick, self.prompt_timeout = tick, prompt_timeout
        self.wake = asyncio.Event()
        self.tasks = {}
        self.locks = {}
        self.task = None
        self.delivery_tasks = {}
        self.delivery_locks = {}
        self.public_url = (public_url or getattr(client, 'url', '')).rstrip('/')
        self.native_sessions = native_sessions

    async def start(self):
        self.task = asyncio.create_task(self.run(), name='ca:thread-coordinator')

    async def close(self):
        if self.task:
            self.task.cancel()
        for task in [*self.tasks.values(), *self.delivery_tasks.values()]:
            task.cancel()
        await asyncio.gather(*[t for t in [self.task, *self.tasks.values(), *self.delivery_tasks.values()] if t], return_exceptions=True)

    async def run(self):
        while True:
            self.wake.clear()
            for thread in self.store.all():
                delivering = self.delivery_tasks.get(thread['id'])
                if not delivering or delivering.done():
                    self.delivery_tasks[thread['id']] = asyncio.create_task(self.deliver_safely(thread))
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
        async with self.delivery_locks.setdefault(thread['id'], asyncio.Lock()):
            rotation = self.store.rotation(thread['id'])
            if rotation and rotation['phase'] not in {'pending', 'cleanup'}:
                return
            thread = self.store.by_id(thread['id'])
            await self.drain_settings(thread)
            for item in self.store.inputs(thread['id']):
                target = self.store.target(item['id'], thread['active_sid'])
                await self.client.request('POST', f'/api/session/{target}/prompt', body=json.loads(item['payload']))
                self.store.delivered(item['id'])

    async def deliver_safely(self, thread):
        try:
            await self.drain(thread)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning('Thread input remains queued thread=%s error=%s', thread['id'], type(exc).__name__)

    async def apply_settings(self, sid, values):
        for key in ('model', 'agent'):
            if key in values:
                await self.client.request('POST', f'/api/session/{sid}/{key}', body={key: values[key]})
        patch = {k: v for k, v in values.items() if k not in {'model', 'agent'}}
        if patch:
            await self.client.request('PATCH', f'/api/session/{sid}', body=patch)

    async def drain_settings(self, thread):
        while values := self.store.settings(thread['id']):
            current = self.store.by_id(thread['id'])
            await self.apply_settings(current['active_sid'], values)
            self.store.settings_applied(thread['id'], current['settings_revision'])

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
                            and thread['retry_at'] <= time.time()):
                        rotation = self.store.request_rotation(tid)
                if not rotation or rotation['retry_at'] > time.time():
                    return
                await self.rotate(thread, rotation)
            except asyncio.CancelledError:
                # Keep the saved phase and deterministic message IDs for restart.
                raise
            except Exception as exc:
                current = self.store.rotation(tid)
                log.warning('Thread step failed thread=%s phase=%s error=%s',
                            tid, (current or {}).get('phase'), type(exc).__name__)
                if current:
                    now = self.store.by_id(tid)
                    if current['phase'] == 'pending':
                        self.store.phase(current['id'], 'pending', error=type(exc).__name__, retry_at=time.time() + 10)
                    elif now['active_sid'] == current['old_sid']:
                        await self.rollback(current, type(exc).__name__)
                    else:
                        self.store.phase(current['id'], 'cleanup', error=type(exc).__name__, retry_at=time.time() + 10)

    async def rollback(self, rotation, reason):
        with suppress(Exception):
            await self.client.interrupt(rotation['new_sid'])
        with suppress(Exception):
            await self.client.request('PATCH', f"/api/session/{rotation['new_sid']}", body={'archived': True})
        self.store.failed(rotation, reason)

    async def abort(self, tid):
        tasks = [t for t in (self.tasks.get(tid), self.delivery_tasks.get(tid)) if t and not t.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        rotation = self.store.rotation(tid)
        if rotation and self.store.by_id(tid)['active_sid'] == rotation['old_sid']:
            await self.rollback(rotation, 'UserInterrupted')
        elif rotation:
            data = json.loads(rotation['data'])
            data['continue_work'] = False
            self.store.phase(rotation['id'], rotation['phase'], data=data)
        rows = self.store.cancel_inputs(tid)
        targets = {self.store.by_id(tid)['active_sid'], *(r['native_sid'] for r in rows if r['native_sid'])}
        for sid in targets:
            with suppress(Exception):
                inbox = await self.client.request('GET', f'/api/session/{sid}/inbox')
                for item in inbox['data']:
                    await self.client.request('DELETE', f"/api/session/{sid}/inbox/{item['id']}")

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
            prompt_index = next((i for i, m in enumerate(page['data']) if m['id'] == mid), 0)
            for message in page['data'][:prompt_index]:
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
            async with self.delivery_locks.setdefault(thread['id'], asyncio.Lock()):
                if self.store.inputs(thread['id']):
                    return
                info = await self.client.session(old)
                inbox = await self.client.request('GET', f'/api/session/{old}/inbox')
                jobs = await self.client.request('GET', '/api/experimental/job',
                                                  params={'sessionID': old, 'descendants': 'true', 'status': 'running'})
                if busy(info) or inbox['data'] or jobs['data'] or info.get('time', {}).get('archived'):
                    return
                if self.native_sessions:
                    title = info.get('title') or thread['title']
                    if title.endswith(' (live)'):
                        title = title[:-7]
                    self.store.rename(thread['id'], title)
                    thread = self.store.by_id(thread['id'])
                data['settings'] = {k: info[k] for k in ('model', 'agent', 'permissions') if k in info}
                data['input_watermark'] = self.store.input_watermark(thread['id'])
                self.store.phase(rid, 'handoff', data=data)
            phase = 'handoff'
        if phase == 'handoff':
            brain = json.loads(thread['brain'])
            marker = 'CA_HANDOFF:' + rid
            if 'checkpoint' not in data:
                previous = await self.brain.read(brain)
                generated = await self.client.request('POST', f'/api/session/{old}/generate', body={'prompt':
                    'Prepare a controlled handoff of this same long-lived conversation. Return text only; do not '
                    'call tools or start new work. Your response will be written by the coordinator, not by you, '
                    f"to the authoritative external brain {brain['path']}. Return a complete concise Markdown "
                    'replacement preserving the project context, wiki references, important facts, user constraints '
                    'and decisions. Include sections for current objective, completed answers (do not repeat), '
                    'unresolved user input, remaining work and the exact next action. Preserve the existing '
                    'PROGRESS headings, including 当前位置 when present; use the same language as the existing file. '
                    'Do not include credentials. At most 250 lines and 32 KiB. '
                    f'First line must be {marker}:CONTINUE if authorized unfinished work remains, or '
                    f'{marker}:IDLE if waiting for a new user request. Do not wrap the result in code fences. '
                    'Include that marker in the saved checkpoint.\n\nExisting authoritative checkpoint:\n' + previous},
                    timeout=self.prompt_timeout)
                checkpoint = generated['data']['text'].strip() + '\n'
                if (marker not in checkpoint.splitlines()[0] or len(checkpoint) < 100
                        or len(checkpoint.splitlines()) > 250 or len(checkpoint.encode()) > 64 * 1024):
                    raise RuntimeError('Generated checkpoint failed validation')
                data.update(checkpoint=checkpoint, digest=hashlib.sha256(checkpoint.encode()).hexdigest(),
                            previous_digest=hashlib.sha256(previous.encode()).hexdigest(),
                            continue_work=marker + ':CONTINUE' in checkpoint.splitlines()[0])
                self.store.phase(rid, 'handoff', data=data)
            current = await self.brain.read(brain)
            if current != data['checkpoint']:
                if hashlib.sha256(current.encode()).hexdigest() != data['previous_digest']:
                    raise RuntimeError('External brain changed concurrently; refusing to overwrite it')
                await self.brain.write(brain, data['checkpoint'])
            if await self.brain.read(brain) != data['checkpoint']:
                raise RuntimeError('External brain write was not confirmed')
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
            old_info = await self.client.session(old)
            settings = {k: old_info[k] for k in ('model', 'agent', 'permissions', 'title', 'metadata') if k in old_info}
            settings.update(self.store.settings(thread['id']))
            settings['metadata'] = {**settings.get('metadata', {}), 'code_anywhere_thread': thread['id'],
                                    'code_anywhere_canonical_session': thread['canonical_sid'],
                                    'code_anywhere_predecessor': old}
            revision = self.store.by_id(thread['id'])['settings_revision']
            if settings.get('archived'):
                raise RuntimeError('Thread was archived while preparing')
            # Model/agent changes made during handoff must be probed too.
            await self.apply_settings(new, {k: v for k, v in settings.items() if k != 'permissions'})
            await self.client.request('PATCH', f'/api/session/{new}', body={'permissions': DENY_TOOLS})
            settings_hash = hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()[:12]
            ready = 'CA_READY:' + rid + ':' + data['digest'] + ':' + settings_hash
            if data.get('ready_fingerprint') != ready:
                probe = await self.client.request('POST', f'/api/session/{new}/generate', body={'prompt':
                    'Read the supplied external-brain checkpoint in your session context. This is a readiness check '
                    'only; do not call tools or continue work. Confirm you can resume the saved objective and '
                    f'constraints by replying exactly: {ready}'}, timeout=self.prompt_timeout)
                if ready not in probe['data']['text']:
                    raise RuntimeError('Successor readiness was not confirmed')
                data['ready_fingerprint'] = ready
                self.store.phase(rid, 'bootstrap', data=data)
            # The successor must still be real and idle before restoring tools.
            info = await self.client.session(new)
            if busy(info):
                raise RuntimeError('Successor is not ready')
            old_info = await self.client.session(old)
            if busy(old_info) or (await self.client.request('GET', f'/api/session/{old}/inbox'))['data']:
                raise RuntimeError('Predecessor received unaccounted input')
            await self.client.request('PATCH', f'/api/session/{new}',
                                      body={'permissions': settings.get('permissions', [])})
            if not self.store.cutover(rotation, settings_revision=revision):
                return
            self.wake.set()  # New input must not wait for predecessor housekeeping.
            phase = 'cleanup'
        if phase == 'cleanup':
            canonical = new if self.native_sessions else thread['canonical_sid']
            live_url = conversation_url(self.public_url, canonical)
            notice = ('This native session has been archived. Continue in the current live conversation '
                      f'{canonical}, available at {live_url}. It is the same long-lived Thread; do not perform project work here. '
                      'If the user writes here, only direct them to that live conversation.')
            await self.client.request('PUT', f'/api/experimental/session/{old}/instructions/entries/{CHECKPOINT_KEY}',
                                      body={'value': notice})
            await self.client.request('PATCH', f'/api/session/{old}', body={'permissions': DENY_TOOLS})
            await self.internal_prompt(old, notice + '\nReply only: 本会话已归档，请到最新会话继续交谈。 '
                                       f'[打开当前会话]({live_url})',
                                       'msg_ca_archive_' + rid, '本会话已归档')
            await self.client.request('PATCH', f'/api/session/{old}',
                                      body={'title': thread['title'] + ' (archived)', 'archived': True})
            if self.native_sessions:
                await self.client.request('PATCH', f'/api/session/{new}',
                                          body={'title': thread['title'] + ' (live)'})
                # Earlier generations must also point at the newest real
                # Session after subsequent rotations, without a redirect proxy.
                for generation in self.store.generations(thread['id']):
                    if generation['state'] != 'archived' or generation['sid'] == old:
                        continue
                    await self.client.request('PUT',
                        f"/api/experimental/session/{generation['sid']}/instructions/entries/{CHECKPOINT_KEY}",
                        body={'value': notice})
                    await self.internal_prompt(generation['sid'], notice +
                        '\nReply only: 本会话已归档，请到最新会话继续交谈。 ' +
                        f'[打开当前会话]({live_url})',
                        'msg_ca_archive_' + rid + '_' + str(generation['generation']), '本会话已归档')
            if (data.get('continue_work') and
                    not self.store.user_input_after(thread['id'], data.get('input_watermark', 0))):
                mid = 'msg_ca_continue_' + rid
                self.store.hide(mid)
                self.store.enqueue(self.store.by_id(thread['id']), {'id': mid, 'text':
                    'The previous generation completed its external-brain handoff. Continue the authorized next '
                    'action from the saved checkpoint; do not repeat completed answers or ask for the same approval.'})
            self.store.phase(rid, 'done')
            self.wake.set()
            log.info('Thread rotated thread=%s generation=%s', thread['id'], new)
