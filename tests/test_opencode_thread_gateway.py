import asyncio
import copy
import json
from pathlib import Path
import re
import tempfile
from types import SimpleNamespace
import unittest

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from src.opencode.client import OpenCodeError
from src.opencode.thread_gateway import ThreadGateway, RAW_PREFIX
from src.opencode.thread_store import ThreadStore
from tests.test_opencode_thread_runtime import Native, FakeBrain


class GatewayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = ThreadStore(Path(self.temp.name) / 'state.db')
        self.native = Native(self.temp.name, FakeBrain())
        self.thread = self.store.register(self.native.sessions['ses_old'], {'path': '/project/recon/PROGRESS.md'})
        self.events = []
        self.idle_stream = False
        self.idle_events = []
        self.interrupt_targets = []
        native_request = self.native.request
        async def paginated(method, path, *, body=None, params=None, timeout=None):
            data = await native_request(method, path, body=body, params=params, timeout=timeout)
            if method == 'GET' and path.endswith('/message'):
                offset = int((params or {}).get('cursor', '0'))
                rows = data['data']
                if (params or {}).get('cursor'):
                    # Test cursors encode their order; native cursors are opaque.
                    if offset < 0:
                        rows.reverse()
                        offset = -offset
                limit = int((params or {}).get('limit', '50'))
                result = {'data': rows[offset:offset + limit], 'cursor': {}}
                if offset + limit < len(rows):
                    next_offset = offset + limit
                    if (params or {}).get('order') == 'desc' or int((params or {}).get('cursor', '0')) < 0:
                        next_offset = -next_offset
                    result['cursor']['next'] = str(next_offset)
                return result
            return data
        self.native.request = paginated
        native_app = web.Application()
        native_app.router.add_route('*', '/{path:.*}', self.native_http)
        self.upstream = TestServer(native_app)
        await self.upstream.start_server()
        self.gateway = ThreadGateway(str(self.upstream.make_url('')).rstrip('/'), self.native, self.store,
                                     SimpleNamespace(wake=asyncio.Event()))
        self.http = TestClient(TestServer(self.gateway.app()))
        await self.http.start_server()

    async def asyncTearDown(self):
        await self.http.close()
        await self.upstream.close()
        self.store.close()
        self.temp.cleanup()

    async def native_http(self, request):
        if request.path == '/':
            return web.Response(text='<html>unmodified native UI</html>', content_type='text/html')
        if request.headers.get('Authorization') != 'Basic test':
            return web.Response(status=401)
        if request.path == '/api/info':
            return web.json_response({'version': '2.5.1'})
        if request.path == '/api/event':
            if self.idle_stream:
                response = web.StreamResponse(headers={'Content-Type': 'text/event-stream'})
                await response.prepare(request)
                for _ in range(8):
                    await asyncio.sleep(.01)
                    for event in self.idle_events:
                        await response.write(('data: ' + json.dumps(event) + '\n\n').encode())
                return response
            return web.Response(text=''.join('data: ' + json.dumps(e) + '\n\n' for e in self.events),
                                content_type='text/event-stream')
        if request.path == '/api/session' and request.method == 'GET':
            rows = list(copy.deepcopy(self.native.sessions).values())
            archive = request.query.get('archived')
            if archive is not None:
                rows = [s for s in rows if bool(s.get('time', {}).get('archived')) == (archive == 'true')]
            return web.json_response({'data': rows, 'cursor': {}})
        if request.path == '/api/session/active':
            return web.json_response({'data': {sid: {'marker': sid} for sid in self.native.sessions}})
        if request.path.endswith('/interrupt'):
            self.interrupt_targets.append(request.path.split('/')[3])
            return web.json_response({'interrupted': True})
        match = re.match(r'/api/session/(ses_[^/]+)$', request.path)
        if match and request.method == 'GET':
            return web.json_response({'data': await self.native.session(match[1])})
        try:
            data = await self.native.request(request.method, request.path,
                                             body=await request.json() if request.can_read_body else None,
                                             params=dict(request.query))
            return web.Response(status=204) if data is None else web.json_response(data)
        except OpenCodeError as exc:
            return web.Response(status=exc.status)

    async def get(self, path, **kwargs):
        return await self.http.get(path, headers={'Authorization': 'Basic test'}, **kwargs)

    def cutover(self):
        rotation = self.store.request_rotation(self.thread['id'])
        self.store.preparing(rotation)
        new = rotation['new_sid']
        self.native.sessions[new] = {**copy.deepcopy(self.native.sessions['ses_old']), 'id': new}
        self.native.sessions['ses_old']['time']['archived'] = 1
        self.native.messages[new] = []
        self.store.cutover(rotation)
        self.store.phase(rotation['id'], 'done')
        return new

    async def test_local_routes_require_native_auth_and_assets_are_unchanged(self):
        response = await self.http.get('/api/session/ses_old/message')
        self.assertEqual(response.status, 401)
        response = await self.http.get('/')
        self.assertEqual(await response.text(), '<html>unmodified native UI</html>')

    async def test_same_native_route_and_default_list_survive_backend_session_replacement(self):
        before = await (await self.get('/api/session/ses_old')).json()
        new = self.cutover()
        after = await (await self.get('/api/session/ses_old')).json()
        listing = await (await self.get('/api/session?archived=false')).json()
        self.assertEqual(before['data']['id'], after['data']['id'])
        self.assertEqual([s['id'] for s in listing['data']], ['ses_old'])
        self.assertNotEqual(new, 'ses_old')
        self.assertEqual(after['data']['title'], 'Project')

    async def test_history_paginates_across_generations_without_showing_control_prompts(self):
        new = self.cutover()
        self.native.messages['ses_old'] += [{'id': 'msg_hidden', 'type': 'user', 'text': 'handoff'}]
        self.store.hide('msg_hidden')
        self.native.messages[new] = [{'id': 'msg_new', 'type': 'user', 'text': 'new conversation input'}]
        page = await (await self.get('/api/session/ses_old/message?order=asc&limit=1')).json()
        self.assertEqual([m['id'] for m in page['data']], ['msg_original'])
        page2 = await (await self.get('/api/session/ses_old/message', params={'cursor': page['cursor']['next'], 'limit': '1'})).json()
        self.assertEqual([m['id'] for m in page2['data']], ['msg_new'])
        self.assertFalse(page2['cursor'])

    async def test_native_prompt_response_is_durable_and_retry_does_not_duplicate(self):
        body = {'id': 'msg_frontend', 'text': 'work', 'delivery': 'steer'}
        for _ in range(2):
            response = await self.http.post('/api/session/ses_old/prompt', json=body, headers={'Authorization': 'Basic test'})
            self.assertEqual(response.status, 200)
            data = (await response.json())['data']
            self.assertEqual(data['sessionID'], 'ses_old')
            self.assertEqual(data['payload']['text'], 'work')
        self.assertEqual(len(self.store.inputs(self.thread['id'])), 1)
        self.assertEqual(self.native.user_prompts, [])

    async def test_sse_uses_the_same_public_session_id_after_rotation(self):
        new = self.cutover()
        self.events = [{'id': 'evt_a', 'type': 'session.text.delta',
            'durable': {'aggregateID': new, 'seq': 3, 'version': 1}, 'data': {
            'sessionID': new, 'assistantMessageID': 'msg_answer', 'ordinal': 0, 'delta': 'hello'}}]
        response = await self.get('/api/event')
        event = json.loads((await response.text()).removeprefix('data: ').strip())
        self.assertEqual(event['data']['sessionID'], 'ses_old')
        self.assertEqual(event['data']['delta'], 'hello')
        self.assertEqual(event['durable']['aggregateID'], 'ses_old')
        self.assertGreater(event['durable']['seq'], 1_000_000_000)

    async def test_old_archive_events_cannot_hide_the_current_thread(self):
        self.cutover()
        self.events = [{'id': 'evt_old', 'type': 'session.archived', 'data': {'sessionID': 'ses_old'}}]
        response = await self.get('/api/event')
        event = json.loads((await response.text()).removeprefix('data: ').strip())
        self.assertEqual(event['data']['sessionID'], RAW_PREFIX + 'ses_old')

    async def test_explicit_first_generation_archive_view_stays_separate_from_live_route(self):
        self.cutover()
        listing = await (await self.get('/api/session?archived=true')).json()
        old_id = listing['data'][0]['id']
        self.assertEqual(old_id, RAW_PREFIX + 'ses_old')
        archive = await (await self.get('/api/session/' + old_id)).json()
        self.assertEqual(archive['data']['id'], old_id)
        self.assertTrue(archive['data']['time']['archived'])

    async def test_active_record_does_not_merge_predecessor_state_into_successor(self):
        new = self.cutover()
        data = await (await self.get('/api/session/active')).json()
        self.assertEqual(data['data'], {'ses_old': {'marker': new}})

    async def test_title_changes_survive_native_204_response(self):
        response = await self.http.patch('/api/session/ses_old', json={'title': 'Renamed'},
                                          headers={'Authorization': 'Basic test'})
        self.assertEqual(response.status, 204)
        self.assertEqual(self.store.resolve('ses_old')['title'], 'Renamed')

    async def test_thread_link_redirects_to_native_stable_session(self):
        import base64
        self.gateway.runtime.public_url = 'https://example.test'
        response = await self.get('/thread/' + self.thread['id'], allow_redirects=False)
        origin = base64.urlsafe_b64encode(b'https://example.test').decode().rstrip('=')
        self.assertEqual(response.status, 302)
        self.assertEqual(response.headers['Location'], f'/server/{origin}/session/ses_old')

    async def test_registration_requires_auth_and_sets_existing_compactions_as_baseline(self):
        from unittest.mock import AsyncMock
        self.gateway.runtime.compactions = AsyncMock()
        self.native.sessions['ses_another'] = {**self.native.sessions['ses_old'], 'id': 'ses_another'}
        body = {'session_id': 'ses_another', 'brain': {'path': '/project/recon/PROGRESS.md'}}
        response = await self.http.post('/ca/threads', json=body)
        self.assertEqual(response.status, 401)
        response = await self.http.post('/ca/threads', json=body, headers={'Authorization': 'Basic test'})
        self.assertEqual(response.status, 200)
        self.assertEqual((await response.json())['data']['canonical_sid'], 'ses_another')
        self.gateway.runtime.compactions.assert_awaited_once_with('ses_another', baseline=True)
        await self.http.post('/ca/threads', json=body, headers={'Authorization': 'Basic test'})
        self.gateway.runtime.compactions.assert_awaited_once()

    async def test_new_native_root_session_is_adopted_only_under_configured_project_roots(self):
        from unittest.mock import AsyncMock
        self.gateway.project_roots = [Path(self.temp.name).resolve()]
        self.gateway.runtime.compactions = AsyncMock()
        project = Path(self.temp.name) / 'new-project'
        project.mkdir()
        response = await self.http.post('/api/session', json={'id': 'ses_webnew', 'title': 'Web project',
            'location': {'directory': str(project)}}, headers={'Authorization': 'Basic test'})
        self.assertEqual(response.status, 200)
        thread = self.store.resolve('ses_webnew')
        self.assertEqual(thread['rotate_after'], 3)
        self.assertTrue((project / 'recon/PROGRESS.md').exists())
        self.gateway.runtime.compactions.assert_awaited_once_with('ses_webnew', baseline=True)
        for sid, extra in [('ses_child', {'parentID': 'ses_webnew'}),
                           ('ses_wizard', {'metadata': {'code_anywhere_project_wizard': 'job'}})]:
            response = await self.http.post('/api/session', json={'id': sid, 'title': sid,
                'location': {'directory': str(project)}, **extra}, headers={'Authorization': 'Basic test'})
            self.assertEqual(response.status, 200)
            self.assertIsNone(self.store.resolve(sid))

    async def test_idle_sse_sends_comment_heartbeats_without_fabricating_model_events(self):
        self.gateway.heartbeat_seconds = .01
        self.idle_stream = True
        response = await self.get('/api/event')
        text = await response.text()
        self.assertIn(': heartbeat\n\n', text)
        self.assertNotIn('data:', text)

    async def test_hidden_events_cannot_starve_downstream_heartbeats(self):
        self.gateway.heartbeat_seconds = .03
        self.idle_stream = True
        self.store.hide('msg_hidden')
        self.idle_events = [{'type': 'session.text.delta', 'data': {'sessionID': 'ses_old',
            'assistantMessageID': 'msg_hidden', 'delta': 'private'}}]
        response = await self.get('/api/event')
        text = await response.text()
        self.assertIn(': heartbeat\n\n', text)
        self.assertNotIn('data:', text)

    async def test_stop_uses_the_current_generation_when_cutover_interleaves(self):
        async def abort(tid):
            self.cutover()
        self.gateway.runtime.abort = abort
        response = await self.http.post('/api/session/ses_old/interrupt',
                                       headers={'Authorization': 'Basic test'})
        self.assertEqual(response.status, 200)
        self.assertEqual(self.interrupt_targets, [self.store.by_id(self.thread['id'])['active_sid']])
        self.assertNotEqual(self.interrupt_targets, ['ses_old'])

    async def test_native_web_creation_without_title_stays_successful_and_can_be_named_later(self):
        from unittest.mock import AsyncMock
        self.gateway.project_roots = [Path(self.temp.name).resolve()]
        self.gateway.runtime.compactions = AsyncMock()
        project = Path(self.temp.name) / 'native-web'
        project.mkdir()
        body = {'id': 'ses_untitled', 'location': {'directory': str(project)}}
        response = await self.http.post('/api/session', json=body, headers={'Authorization': 'Basic test'})
        self.assertEqual(response.status, 200)
        self.assertNotIn('title', (await response.json())['data'])
        self.assertEqual(self.store.resolve('ses_untitled')['title'], 'New session')
        await self.http.post('/api/session', json=body, headers={'Authorization': 'Basic test'})
        self.assertEqual(len([t for t in self.store.all() if t['canonical_sid'] == 'ses_untitled']), 1)
        self.gateway.event({'type': 'session.renamed', 'data': {'sessionID': 'ses_untitled', 'title': 'Real title'}})
        info = await (await self.get('/api/session/ses_untitled')).json()
        self.assertEqual(info['data']['title'], 'Real title')

    async def test_adoption_failure_does_not_turn_committed_native_creation_into_a_ui_error(self):
        from unittest.mock import AsyncMock
        self.gateway.project_roots = [Path(self.temp.name).resolve()]
        self.gateway.runtime.compactions = AsyncMock()
        project = Path(self.temp.name) / 'retry-adoption'
        project.mkdir()
        original = self.gateway.adopt
        self.gateway.adopt = AsyncMock(side_effect=OSError('checkpoint filesystem unavailable'))
        body = {'id': 'ses_recover_adoption', 'location': {'directory': str(project)}}
        response = await self.http.post('/api/session', json=body, headers={'Authorization': 'Basic test'})
        self.assertEqual(response.status, 200)
        self.assertIn('ses_recover_adoption', self.native.sessions)
        self.assertIsNone(self.store.resolve('ses_recover_adoption'))
        self.gateway.adopt = original
        response = await self.get('/api/session/ses_recover_adoption')
        self.assertEqual(response.status, 200)
        self.assertIsNotNone(self.store.resolve('ses_recover_adoption'))
