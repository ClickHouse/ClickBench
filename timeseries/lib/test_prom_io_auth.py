#!/usr/bin/env python3
"""HTTP Basic auth helpers in lib/prom_io.py. No live server required."""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
from lib import prom_io  # noqa: E402


class HttpAuthTests(unittest.TestCase):
    def tearDown(self):
        os.environ.pop("BENCH_HTTP_USER", None)
        os.environ.pop("BENCH_HTTP_PASSWORD", None)

    def test_no_auth(self):
        os.environ.pop("BENCH_HTTP_USER", None)
        self.assertIsNone(prom_io.http_auth())

    def test_basic_tuple(self):
        os.environ["BENCH_HTTP_USER"] = "default"
        os.environ["BENCH_HTTP_PASSWORD"] = "s3cret"
        self.assertEqual(prom_io.http_auth(), ("default", "s3cret"))

    def test_get_passes_auth(self):
        os.environ["BENCH_HTTP_USER"] = "u"
        os.environ["BENCH_HTTP_PASSWORD"] = "p"
        with mock.patch("lib.prom_io.requests.get") as get:
            get.return_value = mock.Mock()
            prom_io.get_response_to_http_api("https://example/query")
            get.assert_called_once()
            self.assertEqual(get.call_args.kwargs["auth"], ("u", "p"))

    def test_post_passes_auth(self):
        os.environ["BENCH_HTTP_USER"] = "u"
        os.environ["BENCH_HTTP_PASSWORD"] = "p"
        with mock.patch("lib.prom_io.requests.post") as post:
            post.return_value = mock.Mock()
            prom_io.post_remote_write("https://example/write", b"body")
            self.assertEqual(post.call_args.kwargs["auth"], ("u", "p"))


if __name__ == "__main__":
    unittest.main()
