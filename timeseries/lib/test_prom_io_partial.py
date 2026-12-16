#!/usr/bin/env python3
"""Assertions for isPartial rejection.

Run: python3 -m lib.test_prom_io_partial
"""

from __future__ import annotations

import json

from lib import prom_io


class _Resp:
    def __init__(self, payload, status_code=200):
        self.status_code = status_code
        self.text = json.dumps(payload)
        self._payload = payload

    def json(self):
        return self._payload


def test_success_without_partial():
    data = prom_io.extract_data_from_http_api_response(
        _Resp({"status": "success", "data": {"resultType": "vector", "result": []}}),
        reject_partial=True,
    )
    assert data["resultType"] == "vector"


def test_reject_top_level_partial():
    try:
        prom_io.extract_data_from_http_api_response(
            _Resp(
                {
                    "status": "success",
                    "isPartial": True,
                    "data": {"resultType": "vector", "result": []},
                }
            ),
            reject_partial=True,
        )
    except Exception as exc:
        assert "isPartial=true" in str(exc)
    else:
        raise AssertionError("expected isPartial error")


def test_allow_partial_when_flag_off():
    data = prom_io.extract_data_from_http_api_response(
        _Resp(
            {
                "status": "success",
                "isPartial": True,
                "data": {"resultType": "vector", "result": []},
            }
        ),
        reject_partial=False,
    )
    assert data["resultType"] == "vector"


def main():
    test_success_without_partial()
    test_reject_top_level_partial()
    test_allow_partial_when_flag_off()
    print("ok")


if __name__ == "__main__":
    main()
