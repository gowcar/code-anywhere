"""Run with python -m unittest in this directory, using the WorkMate venv."""
import os
import sqlite3
import tempfile
from pathlib import Path
from unittest.mock import patch

from aiohttp.test_utils import AioHTTPTestCase

from login import COOKIE, PREFIX, TTL, app_for, destination


class WebLogin(AioHTTPTestCase):
    async def get_application(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        file = str(Path(root.name) / 'state.db')
        self.db = sqlite3.connect(file)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE logical_threads(id,active_sid);
            INSERT INTO logical_threads VALUES('lab','ses_one');
            CREATE TABLE session_v2(id,metadata,time_archived);
            INSERT INTO session_v2 VALUES('ses_old','{"workmate_thread":"lab"}',1);
        """)
        env = patch.dict(os.environ, THREAD_DB=file, SESSION_DB=file, LANDING_THREAD='lab')
        env.start()
        self.addCleanup(env.stop)
        self.now = 100
        self.origin = 'https://example.invalid'
        return app_for(self.origin, b'fixture', lambda: self.now)

    async def login(self):
        r = await self.client.post(PREFIX + '/login', data={'password': 'fixture', 'next': '//host'},
                                   headers={'Origin': self.origin}, allow_redirects=False)
        self.assertEqual(r.headers['Location'], '/')
        for attr in ('secure', 'httponly', 'samesite'):
            self.assertTrue(r.cookies[COOKIE][attr])
        return {COOKIE: r.cookies[COOKIE].value}

    async def test_navigation_preserves_form_origin_and_head_is_read_only(self):
        for path in ['/login', '/logout']:
            for method in ['HEAD', 'GET']:
                r = await self.client.request(method, PREFIX + path, allow_redirects=False)
                self.assertEqual(r.status, 200)
                self.assertEqual(r.headers['Referrer-Policy'], 'same-origin')
        r = await self.client.post(PREFIX + '/login', data={'password': 'fixture'}, headers={'Origin': 'null'})
        self.assertEqual(r.status, 403)

    async def test_rotation(self):
        cookies = await self.login()
        for sid in ['ses_one', 'ses_successor']:
            self.db.execute('UPDATE logical_threads SET active_sid=?', (sid,))
            self.db.commit()
            for path in ['/', PREFIX + '/current/lab']:
                r = await self.client.get(path, cookies=cookies, allow_redirects=False)
                self.assertTrue(r.headers['Location'].endswith('/session/' + sid))
        self.now += TTL
        self.assertEqual((await self.client.get('/check', cookies=cookies)).status, 401)

    async def test_archive_and_logout(self):
        cookies = await self.login()
        args = {'X-Forwarded-Method': 'POST', 'X-Forwarded-Uri': '/api/session/ses_old/prompt'}
        self.assertEqual((await self.client.get('/check', headers=args, cookies=cookies)).status, 409)
        args['X-Forwarded-Method'] = 'GET'
        self.assertEqual((await self.client.get('/check', headers=args, cookies=cookies)).status, 204)
        await self.client.post(PREFIX + '/logout', cookies=cookies, headers={'Origin': self.origin})
        self.assertEqual((await self.client.get('/check', cookies=cookies)).status, 401)

    async def test_anonymous_and_limits(self):
        r = await self.client.get('/check')
        self.assertEqual(r.status, 401)
        self.assertNotIn('WWW-Authenticate', r.headers)
        self.assertEqual(destination('/server/x/session/y?secret=value'), '/server/x/session/y')
        self.assertEqual((await self.client.post(PREFIX + '/login', data={'password': 'fixture'})).status, 403)
        for expected in [401] * 8 + [429]:
            r = await self.client.post(PREFIX + '/login', data={'password': 'invalid'}, headers={'Origin': self.origin})
            self.assertEqual(r.status, expected)
