import tempfile
from pathlib import Path
import unittest

from src.opencode.thread_store import ThreadStore, project_identity


class ThreadStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = ThreadStore(Path(self.tmp.name) / 'state.db')
        self.addCleanup(self.store.close)
        self.info = {'id': 'ses_old', 'title': 'Project', 'location': {'directory': self.tmp.name}}
        self.thread = self.store.register(self.info, {'path': '/project/recon/PROGRESS.md'})

    def test_restart_preserves_thread_and_incomplete_rotation(self):
        rot = self.store.request_rotation(self.thread['id'])
        self.store.preparing(rot)
        other = ThreadStore(Path(self.tmp.name) / 'state.db')
        try:
            self.assertEqual(other.register(self.info, {})['id'], self.thread['id'])
            self.assertEqual(other.request_rotation(self.thread['id'])['id'], rot['id'])
            self.assertEqual(other.resolve(rot['new_sid'])['active_sid'], 'ses_old')
        finally:
            other.close()

    def test_cutover_is_atomic_idempotent_and_keeps_stable_identity(self):
        rot = self.store.request_rotation(self.thread['id'])
        self.store.preparing(rot)
        self.store.cutover(rot)
        self.store.cutover(rot)
        thread = self.store.resolve('ses_old')
        self.assertEqual(thread['active_sid'], rot['new_sid'])
        self.assertEqual(thread['canonical_sid'], 'ses_old')
        self.assertEqual([r['state'] for r in self.store.generations(thread['id'])], ['archived', 'active'])
        self.assertEqual(self.store.rotation(thread['id'])['phase'], 'cleanup')

    def test_input_retry_is_idempotent_and_never_retargets_an_uncertain_send(self):
        row = self.store.enqueue(self.thread, {'id': 'msg_a', 'text': 'do this'})
        self.assertEqual(self.store.enqueue(self.thread, {'text': 'do this', 'id': 'msg_a'}), row)
        self.assertEqual(self.store.target('msg_a', 'ses_old'), 'ses_old')
        self.assertEqual(self.store.target('msg_a', 'ses_new'), 'ses_old')
        with self.assertRaises(ValueError):
            self.store.enqueue(self.thread, {'id': 'msg_a', 'text': 'different'})
        self.assertFalse(self.store.cancel_input('msg_a', self.thread['id']))

    def test_compaction_reconciliation_deduplicates_and_does_not_count_baseline(self):
        self.store.observe_compactions('ses_old', ['before'], baseline=True)
        self.store.observe_compactions('ses_old', ['before', 'one', 'two'])
        self.store.observe_compactions('ses_old', ['one', 'two'])
        self.assertEqual(self.store.resolve('ses_old')['compactions'], 2)

    def test_projection_changes_protocol_identity_without_rewriting_model_text(self):
        rot = self.store.request_rotation(self.thread['id'])
        self.store.preparing(rot)
        self.store.cutover(rot)
        value = {'id': 'evt_a', 'data': {'sessionID': rot['new_sid'], 'text': rot['new_sid'],
                 'metadata': {'id': rot['new_sid']}}}
        result = project_identity(value, self.store)
        self.assertEqual(result['data']['sessionID'], 'ses_old')
        self.assertEqual(result['data']['text'], rot['new_sid'])
        self.assertEqual(result['data']['metadata']['id'], rot['new_sid'])
        self.assertEqual(value['data']['sessionID'], rot['new_sid'])

    def test_failure_before_cutover_does_not_retire_current_session(self):
        rot = self.store.request_rotation(self.thread['id'])
        self.store.phase(rot['id'], 'pending', error='unavailable', retry_at=100)
        self.assertEqual(self.store.resolve('ses_old')['active_sid'], 'ses_old')
        self.assertEqual(self.store.generations(self.thread['id'])[0]['state'], 'active')

    def test_root_thread_cannot_be_created_from_subagent(self):
        with self.assertRaises(ValueError):
            self.store.register({**self.info, 'id': 'ses_child', 'parentID': 'ses_old'}, {})
