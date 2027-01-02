import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from guardian_web import history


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
