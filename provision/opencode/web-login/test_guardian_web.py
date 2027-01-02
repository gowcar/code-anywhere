import asyncio
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase

from guardian_web import URL, history, install


class ArchiveSearch(unittest.TestCase):
    def test_only_public_text_in_archived_threads(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'sessions.db'
            with sqlite3.connect(path) as db:
                db.executescript("""
                    CREATE TABLE project(id,name);
                    CREATE TABLE session_v2(id,project_id,title,time_idle,time_created,time_archived,parent_id,metadata);
                    CREATE TABLE session_message(session_id,type,data);
                    CREATE TABLE session_part(session_id,type,data);
                    INSERT INTO project VALUES(1,'demo');
                    INSERT INTO session_v2 VALUES('ses_one',1,'<archive>',2,1,3,NULL,'{"workmate_thread":"live"}');
                    INSERT INTO session_v2 VALUES('ses_two',1,'current',2,1,NULL,NULL,'{"workmate_thread":"live"}');
                    INSERT INTO session_message VALUES('ses_one','assistant',
                        '{"content":[{"type":"text","text":"public answer"},{"type":"reasoning","text":"private"}]}');
                    INSERT INTO session_message VALUES('ses_one','user','{"text":"question"}');
                    INSERT INTO session_part VALUES('ses_one','text','{"text":"live part"}');
                """)
            db.close()
            with patch.dict(os.environ, SESSION_DB=str(path)):
                for q in ['demo', 'question', 'public answer', 'live part', '']:
                    self.assertIn('&lt;archive&gt;', history('https://example.invalid', q))
                for q in ['current', 'private', 'unknown']:
                    self.assertEqual(history('https://example.invalid', q), '')


class ProjectNotes(unittest.TestCase):
    def test_stable_thread_description_escaped(self):
        from guardian_web import project_card, read_note, save_note
        with tempfile.TemporaryDirectory() as folder, patch.object(Path, 'home', return_value=Path(folder)):
            t = 'thr_' + 'a'*32
            other = 'thr_' + 'b'*32
            save_note(t, ' 管理实例 </textarea><script> ')
            self.assertEqual(read_note(other), '')
            self.assertNotIn('<script>', project_card(t, 'demo'))
            self.assertIn('管理实例', project_card(t, 'renamed'))
            with self.assertRaises(ValueError):
                save_note('../other', 'rejected')


class ProjectCreation(AioHTTPTestCase):
    async def get_application(self):
        app = web.Application()
        self.origin = "https://example.invalid"
        install(app, self.origin, lambda r: r.headers.get("X-Test") == "owner",
                lambda path: web.Response(status=303, headers={"Location": path}), {"Cache-Control": "no-store"})
        self.headers = {"Origin": self.origin, "X-Test": "owner"}
        return app

    async def test_progress_is_authenticated_and_repeated_posts_do_not_duplicate(self):
        ready = asyncio.Event()

        async def slow(name):
            await ready.wait()
            return 'thr_' + 'a'*32

        with patch('guardian_web.create', side_effect=slow) as make, patch('guardian_web.save_note') as save, \
                patch('login.landing', return_value='/server/test/session/ses_one'):
            async def submit(name):
                return await self.client.post(URL, headers=self.headers,
                    data=dict(name=name, confirm="create", about='desc'), allow_redirects=False)
            try:
                r = await asyncio.wait_for(submit('<demo>'), 2)
                self.assertEqual(r.status, 202)
                self.assertIn('&lt;demo&gt;', await r.text())
                self.assertEqual(r.headers['Cache-Control'], 'no-store')
                path = r.headers['Refresh'].split('url=')[1]
                self.assertEqual((await submit('<demo>')).headers['Refresh'], r.headers['Refresh'])
                self.assertEqual((await submit('second')).status, 409)
                self.assertEqual((await self.client.get(path, allow_redirects=False)).status, 303)
                self.assertEqual((await self.client.head(path, headers=self.headers)).status, 202)
            finally:
                ready.set()
            r = await self.client.get(path, headers=self.headers, allow_redirects=False)
            self.assertEqual(r.headers['Location'], '/server/test/session/ses_one')
            make.assert_awaited_once()
            save.assert_called_once_with('thr_' + 'a'*32, 'desc')
