"""SeaTalk summaries use the existing Buddy token file and never expose it."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from src import seatalk_conversation_summary as summary


class SummaryTests(unittest.TestCase):
    def test_requires_protected_buddy_token_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'buddy-token'
            path.write_text('dbp_live_' + 'a' * 16 + '.' + 'b' * 43)
            path.chmod(0o644)
            with patch.object(summary, 'TOKEN_FILE', path), patch('httpx.post') as post:
                with self.assertRaises(RuntimeError):
                    summary.summarize([{'text': 'private', 'summarizable': True}])
                post.assert_not_called()

    def test_sends_only_bounded_text_to_buddy_and_validates_result(self):
        rows = [{'sentAt': 1000, 'sender': 'person', 'text': 'topic', 'summarizable': True},
                {'sentAt': 900, 'sender': 'person', 'text': 'hidden', 'summarizable': False}]
        result = httpx.Response(200, json={'summary': '讨论了 topic。'})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'buddy-token'
            path.write_text('dbp_live_' + 'a' * 16 + '.' + 'b' * 43)
            path.chmod(0o600)
            with patch.object(summary, 'TOKEN_FILE', path), patch('httpx.post', return_value=result) as post:
                self.assertEqual(summary.summarize(rows), '讨论了 topic。')
        request = post.call_args
        self.assertEqual(request.args[0], 'https://buddy.shopee.io' + summary.PATH)
        self.assertFalse(request.kwargs['follow_redirects'])
        body = json.dumps(request.kwargs['json'], ensure_ascii=False)
        self.assertIn('topic', body)
        self.assertNotIn('hidden', body)
        self.assertNotIn('dbp_live_', body)


if __name__ == '__main__':
    unittest.main()
