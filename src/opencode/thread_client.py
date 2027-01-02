"""Telegram-only Thread routing inside the Runtime; no HTTP proxy or UI server."""
from __future__ import annotations

from contextlib import asynccontextmanager
import json
import logging
from pathlib import Path
import re

from .client import OpenCodeClient
from .thread_runtime import ThreadRuntime
from .thread_store import ThreadStore, project_identity

log = logging.getLogger(__name__)
SESSION = re.compile(r'^(/api/(?:experimental/)?session/)(ses_[^/]+)(.*)$')


class ThreadClient:
    def __init__(self, native, store, *, project_roots=(), public_url='', seeds=(), run=False):
        self.native, self.store = native, store
        self.url = native.url
        self.roots = [Path(p).expanduser().resolve() for p in project_roots]
        self.seeds, self.run_coordinator = seeds, run
        self.single_project_thread = False
        self.runtime = ThreadRuntime(native, store, public_url=public_url, native_sessions=True)

    @classmethod
    def configured(cls, url, password, config, *, run=False):
        instance = cls(OpenCodeClient(url, password), ThreadStore(Path(config['state'])),
                   project_roots=config.get('project_roots', []),
                   public_url=config.get('public_url', ''), seeds=config.get('threads', []), run=run)

        instance.single_project_thread = bool(config.get("single_project_thread"))
        return instance

    async def __aenter__(self):
        await self.native.__aenter__()
        if self.run_coordinator:
            await self.runtime.start()
        return self

    async def __aexit__(self, *args):
        await self.runtime.close()
        await self.native.__aexit__(*args)
        self.store.close()

    async def register(self, info, brain):
        if not isinstance(brain, dict) or not Path(brain.get('path', '')).is_absolute():
            raise ValueError('An absolute authoritative checkpoint path is required')
        # Capture the baseline before registration; a failed read must not turn
        # historical compactions into new ones on the next coordinator tick.
        if found := self.store.resolve(info['id']):
            return found
        page = await self.native.request('GET', f"/api/session/{info['id']}/message",
            params={'type': 'compaction', 'order': 'desc', 'limit': '200'})
        thread = self.store.register(info, brain)
        self.store.observe_compactions(info['id'],
            [m['id'] for m in page['data'] if m.get('status') == 'completed'], baseline=True)
        self.runtime.wake.set()
        return thread

    async def discover(self):
        for seed in self.seeds:
            if not self.store.resolve(seed['session_id']):
                await self.register(await self.native.session(seed['session_id']), seed['brain'])
        params = {'limit': '100', 'order': 'desc'}
        seen = set()
        while True:
            page = await self.native.request('GET', '/api/session', params=params)
            rows = page['data']
            fresh = [s for s in rows if s['id'] not in seen]
            if not fresh:
                break
            for info in fresh:
                seen.add(info['id'])
                if (self.store.resolve(info['id']) or info.get('parentID')
                        or info.get('time', {}).get('archived')
                        or (info.get('metadata') or {}).get('code_anywhere_project_wizard')):
                    continue
                directory = Path(info['location']['directory']).resolve()
                if not directory.is_dir() or not any(directory != r and directory.is_relative_to(r) for r in self.roots):
                    continue
                if self.single_project_thread:
                    # Nested folders belong to the top-level project. A second root session
                    # must not silently create another Telegram topic for the same project.
                    if any(directory.is_relative_to(Path(t['directory']).resolve()) for t in self.store.all()):
                        continue
                users = await self.native.request('GET', f"/api/session/{info['id']}/message",
                                                  params={'type': 'user', 'limit': '1'})
                if not users['data']:
                    continue
                brain = next((json.loads(t['brain']) for t in self.store.all()
                              if t['directory'] == str(directory)), None)
                if brain is None:
                    from src.recon import ensure_skeleton
                    ensure_skeleton(str(directory))
                    brain = {'path': str(directory / 'recon/PROGRESS.md')}
                try:
                    await self.register(info, brain)
                except Exception as exc:
                    log.warning('Thread discovery deferred session=%s error=%s', info['id'], type(exc).__name__)
            cursor = page.get('cursor', {}).get('next')
            if not cursor:
                break
            params = {'cursor': cursor, 'limit': '100'}

    async def request(self, method, path, *, body=None, params=None, timeout=None):
        if path == '/ca/threads':
            if method == 'GET':
                await self.discover()
                return {'data': self.store.all()}
            if method == 'POST':
                thread = await self.register(await self.native.session(body['session_id']), body['brain'])
                return {'data': thread}
            raise ValueError('Unsupported Thread operation')
        match = SESSION.match(path)
        thread = self.store.resolve(match[2]) if match else None
        if not thread:
            return await self.native.request(method, path, body=body, params=params, timeout=timeout)
        suffix = match[3]
        if suffix == '/prompt' and method == 'POST':
            row = self.store.enqueue(thread, body)
            self.runtime.wake.set()
            return {'data': {'id': row['id']}}
        if ((method == 'PATCH' and not suffix) or
                (method == 'POST' and suffix in {'/model', '/agent'})):
            self.store.set_settings(thread['id'], body)
            self.runtime.wake.set()
            return None
        result = await self.native.request(method, match[1] + thread['active_sid'] + suffix,
                                           body=body, params=params, timeout=timeout)
        return project_identity(result, self.store)

    async def create_session(self, *args, **kwargs):
        return await self.native.create_session(*args, **kwargs)

    async def session(self, sid):
        thread = self.store.resolve(sid)
        info = await self.native.session(thread['active_sid'] if thread else sid)
        return project_identity(info, self.store)

    async def prompt(self, sid, text, message_id, *, files=None):
        body = {'id': message_id, 'text': text}
        if files:
            body['files'] = files
        return await self.request('POST', f'/api/session/{sid}/prompt', body=body)

    async def interrupt(self, sid):
        thread = self.store.resolve(sid)
        if thread:
            await self.runtime.abort(thread['id'])
            sid = self.store.by_id(thread['id'])['active_sid']
        return await self.native.interrupt(sid)

    async def messages(self, sid):
        thread = self.store.resolve(sid)
        generations = self.store.generations(thread['id']) if thread else [{'sid': sid, 'state': 'active'}]
        for generation in generations:
            if generation['state'] not in {'active', 'archived'}:
                continue
            async for message in self.native.messages(generation['sid']):
                if not self.store.hidden(message['id']):
                    yield project_identity(message, self.store)

    @asynccontextmanager
    async def events(self):
        async with self.native.events() as stream:
            async def routed():
                async for event in stream:
                    data = event.get('data', {})
                    sid = data.get('sessionID') or data.get('form', {}).get('sessionID')
                    thread = self.store.resolve(sid) if sid else None
                    if thread:
                        if sid != thread['active_sid']:
                            continue
                        rotation = self.store.rotation(thread['id'])
                        if rotation and rotation['phase'] not in {'pending', 'cleanup'}:
                            continue
                        if any(self.store.hidden(data[k]) for k in ('assistantMessageID', 'messageID', 'inboxID') if data.get(k)):
                            continue
                    yield project_identity(event, self.store)
            yield routed()
