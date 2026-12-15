#!/usr/bin/env python3
"""query_runner extra --param and auth flags. No live PromQL server required."""

import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)
import lib.query_runner as qr  # noqa: E402


class RunOnceParamsTests(unittest.TestCase):
    def test_instant_passes_params(self):
        q = {"type": "instant", "query": "up"}
        times = {"time": 1}
        with mock.patch("lib.query_runner.prom_io.get_response_to_http_api_query") as fn:
            fn.return_value = mock.Mock()
            qr.run_once(
                "https://example/prometheus/api/v1",
                q,
                times,
                extra_params={"database": "prometheus", "table": "metrics"},
                auth=("default", "pw"),
            )
            kwargs = fn.call_args.kwargs
            self.assertEqual(kwargs["params"]["database"], "prometheus")
            self.assertEqual(kwargs["params"]["table"], "metrics")
            self.assertEqual(kwargs["auth"], ("default", "pw"))


if __name__ == "__main__":
    unittest.main()
