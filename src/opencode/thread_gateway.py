"""Native HTTP/SSE compatibility boundary with stable logical session identities.

UI assets are forwarded unchanged. This service owns no model credentials and
authenticates locally handled requests against the upstream server itself.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
from pathlib import Path
import re
import sqlite3
import time
from urllib.parse import quote

from aiohttp import web, ClientSession, ClientTimeout, WSMsgType, ClientError

from .client import OpenCodeError, decode_sse
from .thread_store import project_identity, SEQUENCE_STRIDE

log = logging.getLogger(__name__)
SESSION_PATH = re.compile(r'^(/api/(?:experimental/)?session/)(ses_[^/]+)(.*)$')
HOP = {'connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization', 'te',
       'trailers', 'trailer', 'transfer-encoding', 'upgrade', 'content-length', 'content-encoding'}
RAW_PREFIX = 'ses_ca_archive_'


def cursor_encode(value):
    return 'ca.' + base64.urlsafe_b64encode(json.dumps(value, separators=(',', ':')).encode()).decode().rstrip('=')


def cursor_decode(value):
    if not value.startswith('ca.'):
        raise ValueError('Invalid thread history cursor')
    return json.loads(base64.urlsafe_b64decode(value[3:] + '=' * (-len(value[3:]) % 4)))


class ThreadGateway:
    def __init__(self, upstream, client, store, runtime=None, *, project_roots=()):
        self.upstream, self.client, self.store, self.runtime = upstream.rstrip('/'), client, store, runtime
        self.http = None
        self.project_roots = [Path(p).expanduser().resolve() for p in project_roots]
        self.heartbeat_seconds = 15

    async def adopt(self, info):
        if info.get('parentID') or (info.get('metadata') or {}).get('code_anywhere_project_wizard'):
            return
        directory = Path(info['location']['directory']).resolve()
        if not any(directory.is_relative_to(root) and directory != root for root in self.project_roots):
            return
        if not directory.is_dir() or self.store.resolve(info['id']):
            return
        # Other Threads in the same project may use a Node-backed brain.
        brain = next((json.loads(t['brain']) for t in self.store.all() if t['directory'] == str(directory)), None)
        if not brain:
            from src.recon import ensure_skeleton
            ensure_skeleton(str(directory))
            brain = {'path': str(directory / 'recon/PROGRESS.md')}
        thread = self.store.register(info, brain)
        if self.runtime:
            await self.runtime.compactions(thread['active_sid'], baseline=True)
            self.runtime.wake.set()

    async def adopt_safely(self, info):
        try:
            await self.adopt(info)
        except (OpenCodeError, OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
            # Native creation already committed. Do not report it as failed or
            # make the UI create another Session. Its next detail fetch retries
            # adoption using the native Session as the durable receipt.
            log.warning('Native session created; Thread registration deferred session=%s error=%s',
                        info.get('id'), type(exc).__name__)

    def app(self):
        app = web.Application(client_max_size=32 * 1024 * 1024)
        app.router.add_route('*', '/{path:.*}', self.handle)
        app.cleanup_ctx.append(self.lifecycle)
        return app

    async def lifecycle(self, app):
        self.http = ClientSession(timeout=ClientTimeout(total=None, sock_connect=15), read_bufsize=8 << 20)
        yield
        await self.http.close()

    async def authorize(self, request):
        async with self.http.get(self.upstream + '/api/info', headers=self.headers(request), allow_redirects=False) as r:
            if r.status != 200:
                raise web.HTTPUnauthorized()

    @staticmethod
    def headers(request):
        headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP | {'accept-encoding'}}
        # Browsers offer br/zstd even when the Python transport has no decoder.
        headers['Accept-Encoding'] = 'gzip, deflate'
        return headers

    def native_identity(self, value):
        if isinstance(value, list):
            return [self.native_identity(v) for v in value]
        if not isinstance(value, dict):
            return value
        result = {}
        for key, item in value.items():
            if key in {'id', 'sessionID', 'parentID'} and isinstance(item, str):
                thread = self.store.resolve(item)
                result[key] = thread['active_sid'] if thread and item == thread['canonical_sid'] else item
            elif key in {'text', 'summary', 'input', 'output', 'metadata', 'content'}:
                result[key] = item
            else:
                result[key] = self.native_identity(item)
        return result

    def public_info(self, info, thread):
        result = project_identity(info, self.store)
        result['id'] = thread['canonical_sid']
        result['title'] = thread['title']
        result.setdefault('time', {})['created'] = thread['created']
        return result

    def event(self, event):
        data = event.get('data', {})
        sid = data.get('sessionID') if isinstance(data, dict) else None
        thread = self.store.resolve(sid) if sid else None
        if not thread:
            return project_identity(event, self.store)
        rot = self.store.rotation(thread['id'])
        if sid != thread['active_sid']:
            # Native archived sessions remain inspectable; they must not mutate
            # the current logical session's cache after cutover.
            if rot and sid == rot['new_sid']:
                return None
            if sid == thread['canonical_sid']:
                return self.raw_identity(event, sid, RAW_PREFIX + sid)
            return event
        if rot and rot['phase'] not in {'pending', 'cleanup'}:
            if not event['type'].startswith('session.execution.'):
                return None
        for key in ('assistantMessageID', 'messageID', 'inboxID'):
            if data.get(key) and self.store.hidden(data[key]):
                return None
        if event['type'] == 'session.renamed' and isinstance(data.get('title'), str):
            self.store.rename(thread['id'], data['title'])
        return project_identity(event, self.store)

    async def history(self, thread, query):
        limit = int(query.get('limit', 50))
        if not 1 <= limit <= 200:
            raise ValueError('History limit must be between 1 and 200')
        order, index, native_cursor = query.get('order', 'desc'), 0, None
        message_type = query.get('type')
        if token := query.get('cursor'):
            if token.startswith('ca.'):
                saved = cursor_decode(token)
                if saved['t'] != thread['id']:
                    raise ValueError('Cursor belongs to a different thread')
                order, index, native_cursor, message_type = saved['o'], saved['g'], saved['c'], saved.get('f')
            else:
                # Existing native clients can retain a pre-gateway cursor.
                native_cursor = token
                index = -1
        if order not in {'asc', 'desc'}:
            raise ValueError('Invalid history order')
        generations = [g for g in self.store.generations(thread['id']) if g['state'] in {'active', 'archived'}]
        if order == 'desc':
            generations.reverse()
        if index == -1:
            index = next(i for i, g in enumerate(generations) if g['sid'] == thread['canonical_sid'])
        if not 0 <= index <= len(generations):
            raise ValueError('Invalid generation cursor')
        result = []
        # A page may contain only internal checkpoints. Bound work per request
        # without losing its continuation cursor.
        pages = 0
        while index < len(generations) and len(result) < limit and pages < 32:
            sid = generations[index]['sid']
            params = {'limit': str(limit - len(result))}
            params['cursor' if native_cursor else 'order'] = native_cursor or order
            if message_type:
                params['type'] = message_type
            page = await self.client.request('GET', f'/api/session/{sid}/message', params=params)
            self.store.remember_messages(sid, page['data'])
            result.extend(m for m in page['data'] if not self.store.hidden(m['id']))
            native_cursor = page.get('cursor', {}).get('next')
            if not native_cursor:
                index += 1
            pages += 1
        cursor = {}
        if index < len(generations):
            cursor['next'] = cursor_encode({'t': thread['id'], 'o': order, 'g': index, 'c': native_cursor, 'f': message_type})
        return {'data': project_identity(result, self.store), 'cursor': cursor}

    def queued(self, thread, row):
        payload = json.loads(row['payload'])
        return {'id': row['id'], 'sessionID': thread['canonical_sid'], 'type': 'user',
                'time': {'created': row['created']}, 'delivery': payload.get('delivery', 'steer'),
                'payload': {k: v for k, v in payload.items() if k not in {'id', 'resume', 'delivery'}}}

    async def handle(self, request):
        try:
            return await self.dispatch(request)
        except (ValueError, KeyError, TypeError, json.JSONDecodeError):
            return web.json_response({'error': 'Invalid thread request'}, status=400)
        except OpenCodeError as exc:
            return web.json_response({'error': 'Native session request failed'}, status=exc.status)
        except (ClientError, ConnectionError, OSError, asyncio.TimeoutError) as exc:
            log.warning('Native gateway transport unavailable (%s)', type(exc).__name__)
            return web.json_response({'error': 'OpenCode unavailable; accepted inputs remain queued'}, status=503)

    async def dispatch(self, request):
        path = request.path
        if request.method == 'GET' and path.startswith('/thread/'):
            thread = self.store.by_id(path.split('/')[-1])
            if not thread:
                raise web.HTTPNotFound()
            # Redirect contains no credential or conversation content. Native
            # API authentication still applies when the upstream UI loads it.
            origin = (self.runtime.public_url if self.runtime and getattr(self.runtime, 'public_url', None)
                      else str(request.url.origin()))
            encoded = base64.urlsafe_b64encode(origin.encode()).decode().rstrip('=')
            raise web.HTTPFound(f"/server/{encoded}/session/{thread['canonical_sid']}")
        match = SESSION_PATH.match(path)
        sid = match[2] if match else None
        raw = sid and sid.startswith(RAW_PREFIX)
        if raw:
            native = sid[len(RAW_PREFIX):]
            if not self.store.resolve(native):
                raise web.HTTPNotFound()
            path = match[1] + native + match[3]
        thread = self.store.resolve(sid) if sid and not raw else None
        # A real archived generation is deliberately not the stable route.
        managed = thread and sid == thread['canonical_sid']
        local = path.startswith('/ca/') or managed or path in {'/api/session', '/api/session/active'}
        if local:
            await self.authorize(request)
        if path == '/ca/threads' and request.method == 'GET':
            return web.json_response({'data': [{k: v for k, v in t.items() if k != 'brain'} for t in self.store.all()]})
        if path == '/ca/threads' and request.method == 'POST':
            body = await request.json()
            info = await self.client.session(body['session_id'])
            brain = body['brain']
            if not isinstance(brain, dict) or not isinstance(brain.get('path'), str) or not brain['path'].startswith('/'):
                raise ValueError('An absolute authoritative checkpoint path is required')
            new = self.store.resolve(info['id']) is None
            thread = self.store.register(info, brain, rotate_after=int(body.get('rotate_after', 3)))
            if new and self.runtime:
                await self.runtime.compactions(thread['active_sid'], baseline=True)
            return web.json_response({'data': {k: v for k, v in thread.items() if k != 'brain'}})
        if path.startswith('/ca/thread/'):
            parts = path.split('/')
            t = self.store.by_id(parts[3]) if len(parts) > 3 else None
            if not t:
                raise web.HTTPNotFound()
            if len(parts) == 5 and parts[4] == 'rotate' and request.method == 'POST':
                rotation = self.store.request_rotation(t['id'])
                return web.json_response({'id': rotation['id'], 'phase': rotation['phase']}, status=202)
            if request.method == 'GET':
                return web.json_response({'data': {k: v for k, v in t.items() if k != 'brain'},
                                          'generations': self.store.generations(t['id']),
                                          'rotation': self.store.rotation(t['id'])})
            raise web.HTTPMethodNotAllowed(request.method, ['GET', 'POST'])
        if managed:
            suffix = match[3]
            thread = self.store.by_id(thread['id'])
            if request.method in {'PATCH', 'POST'} and (suffix in {'/model', '/agent'} or
                                                       (not suffix and request.method == 'PATCH')):
                values = await request.json()
                allowed = {'title', 'metadata', 'permissions', 'archived', 'model', 'agent'}
                if not values or not set(values) <= allowed:
                    raise ValueError('Unsupported session settings')
                self.store.set_settings(thread['id'], values)
                if self.runtime:
                    self.runtime.wake.set()
                return web.Response(status=204)
            if suffix == '/prompt' and request.method == 'POST':
                body = await request.json()
                if not isinstance(body.get('text'), str):
                    raise ValueError('Text is required')
                row = self.store.enqueue(thread, body)
                if self.runtime:
                    self.runtime.wake.set()
                return web.json_response({'data': self.queued(thread, row)})
            if suffix == '/message' and request.method == 'GET':
                return web.json_response(await self.history(thread, request.query))
            if suffix == '/log' and request.method == 'GET':
                return await self.log_stream(request, thread)
            if suffix == '/export' and request.method == 'GET':
                transfer = None
                messages = []
                for generation in self.store.generations(thread['id']):
                    if generation['state'] not in {'active', 'archived'}:
                        continue
                    exported = await self.client.request('GET',
                        f"/api/experimental/session/{generation['sid']}/export", params=dict(request.query))
                    messages.extend(m for m in exported['data']['messages'] if not self.store.hidden(m['id']))
                    if generation['sid'] == thread['active_sid']:
                        transfer = exported['data']
                transfer['messages'] = messages
                transfer['info']['id'] = thread['canonical_sid']
                return web.json_response(project_identity({'data': transfer}, self.store))
            if suffix == '/inbox' and request.method == 'GET':
                data = await self.client.request('GET', f"/api/session/{thread['active_sid']}/inbox")
                rows = self.store.inputs(thread['id'])
                seen = {m['id'] for m in data['data']}
                data['data'].extend(self.queued(thread, row) for row in rows if row['id'] not in seen)
                return web.json_response(project_identity(data, self.store))
            if suffix.startswith('/inbox/') and request.method == 'DELETE':
                if self.store.cancel_input(suffix.rsplit('/', 1)[-1], thread['id']):
                    return web.Response(status=204)
            if suffix == '/interrupt' and request.method == 'POST' and self.runtime:
                await self.runtime.abort(thread['id'])
                thread = self.store.by_id(thread['id'])
            native = thread['active_sid']
            if suffix.startswith('/message/') and request.method == 'GET':
                mid = suffix.rsplit('/', 1)[-1]
                owner = self.store.owner(mid)
                if owner and self.store.resolve(owner)['id'] == thread['id']:
                    native = owner
                else:
                    for g in reversed(self.store.generations(thread['id'])):
                        if g['state'] == 'preparing':
                            continue
                        try:
                            item = await self.client.request('GET', f"/api/session/{g['sid']}{suffix}")
                            return web.json_response(project_identity(item, self.store))
                        except OpenCodeError as exc:
                            if exc.status != 404:
                                raise
                    raise web.HTTPNotFound()
            path = match[1] + native + suffix
        if path == '/api/event' or request.headers.get('Upgrade', '').lower() == 'websocket':
            return await self.streaming(request, path)
        body = await request.read()
        if body and request.content_type == 'application/json' and not raw:
            body = json.dumps(self.native_identity(json.loads(body)), ensure_ascii=False).encode()
        query = dict(request.query)
        for key in ('sessionID', 'parentID'):
            if key in query and (t := self.store.resolve(query[key])) and query[key] == t['canonical_sid']:
                query[key] = t['active_sid']
        async with self.http.request(request.method, self.upstream + path, params=query,
                                     data=body, headers=self.headers(request), allow_redirects=False) as response:
            content = await response.read()
            headers = {k: v for k, v in response.headers.items() if k.lower() not in HOP}
            if response.status < 300 and 'application/json' in response.headers.get('Content-Type', ''):
                data = json.loads(content)
                if request.path == '/api/session' and request.method == 'POST':
                    await self.adopt_safely(data['data'])
                elif (match and not match[3] and not managed and not raw and request.method == 'GET'):
                    await self.adopt_safely(data['data'])
                elif request.path == '/api/session' and request.method == 'GET':
                    rows = data.get('data', []) if isinstance(data, dict) else data
                    archived = request.query.get('archived') == 'true'
                    visible = []
                    for info in rows:
                        t = self.store.resolve(info['id'])
                        if not t:
                            visible.append(info)
                        elif archived:
                            info['id'] = RAW_PREFIX + info['id'] if info['id'] == t['canonical_sid'] else info['id']
                            visible.append(info)
                        elif info['id'] == t['active_sid']:
                            visible.append(self.public_info(info, t))
                    if isinstance(data, dict):
                        data['data'] = visible
                    else:
                        data = visible
                elif managed and not match[3] and request.method == 'GET':
                    data['data'] = self.public_info(data['data'], thread)
                elif request.path == '/api/session/active' and isinstance(data, dict):
                    records = data.get('data', data)
                    if isinstance(records, dict):
                        filtered = {key: value for key, value in records.items()
                                    if not (t := self.store.resolve(key)) or key == t['active_sid']}
                        if 'data' in data:
                            data['data'] = filtered
                        else:
                            data = filtered
                    data = project_identity(data, self.store)
                elif raw:
                    # Preserve an explicit first-generation archive view's route.
                    data = self.raw_identity(data, native, sid)
                elif not (thread and not managed):
                    data = project_identity(data, self.store)
                content = json.dumps(data, ensure_ascii=False).encode()
            if response.status < 300 and managed and request.method == 'PATCH' and not match[3] and body:
                changed = json.loads(body)
                if 'title' in changed:
                    self.store.rename(thread['id'], changed['title'])
            return web.Response(status=response.status, body=content, headers=headers)

    @staticmethod
    def raw_identity(value, native, public):
        if isinstance(value, list):
            return [ThreadGateway.raw_identity(v, native, public) for v in value]
        if isinstance(value, dict):
            return {k: public if k in {'id', 'sessionID', 'parentID'} and v == native
                    else ThreadGateway.raw_identity(v, native, public) if isinstance(v, (dict, list)) else v
                    for k, v in value.items()}
        return value

    async def log_stream(self, request, thread):
        after = int(request.query.get('after', '0'))
        if after < 0:
            raise ValueError('Invalid log cursor')
        follow = request.query.get('follow') == 'true'
        output = web.StreamResponse(headers={'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache',
                                            'X-Accel-Buffering': 'no'})
        await output.prepare(request)
        try:
            while True:
                marker = None
                for generation in self.store.generations(thread['id']):
                    if generation['state'] not in {'active', 'archived'}:
                        continue
                    base = generation['generation'] * SEQUENCE_STRIDE
                    if after >= base + SEQUENCE_STRIDE:
                        continue
                    url = f"{self.upstream}/api/experimental/session/{generation['sid']}/log"
                    async with self.http.get(url, params={'after': str(max(0, after - base)), 'follow': 'false'},
                                             headers=self.headers(request)) as response:
                        if response.status != 200:
                            raise ConnectionError('Native durable log unavailable')
                        async for event in decode_sse(response.content):
                            projected = project_identity(event, self.store)
                            sequence = projected.get('durable', projected).get('seq', after)
                            after = max(after, sequence)
                            if event['type'] == 'log.synced':
                                marker = projected
                                continue
                            data = event.get('data', {})
                            if any(self.store.hidden(data[k]) for k in ('assistantMessageID', 'messageID', 'inboxID') if data.get(k)):
                                continue
                            if generation['generation'] and event['type'] == 'session.created':
                                continue
                            await output.write(('data: ' + json.dumps(projected, ensure_ascii=False) + '\n\n').encode())
                if marker:
                    await output.write(('data: ' + json.dumps(marker) + '\n\n').encode())
                if not follow:
                    return output
                await asyncio.sleep(1)
        except (ConnectionError, asyncio.CancelledError):
            return output

    async def streaming(self, request, path):
        if request.headers.get('Upgrade', '').lower() == 'websocket':
            async with self.http.ws_connect(self.upstream + path, params=request.query, headers=self.headers(request)) as upstream:
                downstream = web.WebSocketResponse()
                await downstream.prepare(request)
                async def pump(source, target):
                    async for msg in source:
                        if msg.type == WSMsgType.TEXT:
                            await target.send_str(msg.data)
                        elif msg.type == WSMsgType.BINARY:
                            await target.send_bytes(msg.data)
                        else:
                            break
                tasks = [asyncio.create_task(pump(upstream, downstream)), asyncio.create_task(pump(downstream, upstream))]
                try:
                    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                return downstream
        async with self.http.get(self.upstream + path, params=request.query, headers=self.headers(request)) as response:
            if response.status != 200:
                return web.Response(status=response.status, body=await response.read())
            stream = web.StreamResponse(headers={'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache',
                                                'X-Accel-Buffering': 'no'})
            await stream.prepare(request)
            events = decode_sse(response.content)
            pending = asyncio.create_task(anext(events))
            last_write = time.monotonic()
            try:
                while True:
                    remaining = max(0, self.heartbeat_seconds - (time.monotonic() - last_write))
                    ready, _ = await asyncio.wait({pending}, timeout=remaining)
                    if not ready:
                        await stream.write(b': heartbeat\n\n')
                        last_write = time.monotonic()
                        continue
                    try:
                        event = pending.result()
                    except StopAsyncIteration:
                        break
                    pending = asyncio.create_task(anext(events))
                    if projected := self.event(event):
                        await stream.write(('data: ' + json.dumps(projected, ensure_ascii=False) + '\n\n').encode())
                        last_write = time.monotonic()
            except (ConnectionError, asyncio.CancelledError):
                pass
            finally:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
                await events.aclose()
            return stream
