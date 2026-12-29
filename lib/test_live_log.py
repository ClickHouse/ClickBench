import importlib.util
import io
import json
import os
import signal
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch


class LiveLogTest(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('live_log', Path(__file__).with_name('live-log.py'))
        self.log = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, LIVE_LOG_RUN_ID='test'):
            spec.loader.exec_module(self.log)

    def test_retry_preserves_backlog_and_eof(self):
        uploader = self.log.Uploader()
        uploader.add(b'first')
        failure = urllib.error.HTTPError('http://localhost/', 500, 'Too many parts', {}, io.BytesIO())
        with patch('urllib.request.urlopen', side_effect=[failure, TimeoutError(), io.BytesIO()]) as post, \
                patch('time.sleep') as sleep:
            uploader.flush()
            uploader.add(b'last')
            # The EOF row pushes the batch over the normal backlog limit.
            self.log.MAX_PENDING_BYTES = uploader.pending_bytes
            uploader.finish()

        sleep.assert_called_once()
        _, initial, retry = post.call_args_list
        body = initial.args[0].data
        self.assertEqual(retry.args[0].data, body)
        rows = [json.loads(line) for line in body.splitlines()]
        self.assertEqual([(r['line_number'], r['line'], r['eof']) for r in rows],
                         [(1, 'first', False), (2, 'last', False), (3, '', True)])
        self.assertFalse(uploader.pending)

    def test_shutdown_deadline_is_not_extended(self):
        with patch('signal.alarm') as alarm:
            self.log.on_signal(signal.SIGTERM, None)
            self.log.on_signal(signal.SIGINT, None)
            alarm.assert_called_once_with(60)
            with self.assertRaises(SystemExit) as exit_status:
                self.log.on_signal(signal.SIGALRM, None)
            self.assertEqual(exit_status.exception.code, 0)
