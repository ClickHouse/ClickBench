#!/usr/bin/env python3
"""Assertions for the relative scoring helpers.

Run: python3 -m lib.test_relative_score
"""

from __future__ import annotations

import sys

from lib.compare import (
    MISSING_RESULT_FLOOR_S,
    RELATIVE_TIME_ADD_S,
    cold_latency,
    geomean,
    missing_query_penalty_s,
    relative_geomean_for_backend,
    relative_query_ratio,
    warm_latency,
)


def test_warm_excludes_cold():
    q = {"latencies": [10.0, 3.0, 4.0]}
    assert cold_latency(q) == 10.0
    assert warm_latency(q) == 3.0
    assert warm_latency({"latencies": [7.0]}) == 7.0
    assert warm_latency({"latencies": []}) is None


def test_relative_ratio_cushion():
    # Best system: ratio == 1.0 even with cushion.
    assert relative_query_ratio(0.1, 0.1) == 1.0
    # Sub-10ms times are softened by the cushion.
    ratio = relative_query_ratio(0.001, 0.001)
    assert ratio == 1.0
    slow = relative_query_ratio(0.1, 0.001)
    expected = (RELATIVE_TIME_ADD_S + 0.1) / (RELATIVE_TIME_ADD_S + 0.001)
    assert abs(slow - expected) < 1e-12


def test_missing_penalty_floor():
    assert missing_query_penalty_s([]) == 2 * MISSING_RESULT_FLOOR_S
    assert missing_query_penalty_s([1.0, 10.0]) == 2 * MISSING_RESULT_FLOOR_S
    assert missing_query_penalty_s([400.0, 10.0]) == 2 * 400.0


def test_relative_geomean_two_systems():
    # Two queries, two systems with large times so the 10ms cushion is
    # negligible: A is ~2x faster on q1 and ~2x slower on q2.
    rows = [
        {
            "name": "q1",
            "backends": {
                "a": {"ok": True, "cold_s": 100.0},
                "b": {"ok": True, "cold_s": 200.0},
            },
        },
        {
            "name": "q2",
            "backends": {
                "a": {"ok": True, "cold_s": 2000.0},
                "b": {"ok": True, "cold_s": 1000.0},
            },
        },
    ]
    backends = ["a", "b"]
    ga = relative_geomean_for_backend(rows, backends, "a", "cold_s")
    gb = relative_geomean_for_backend(rows, backends, "b", "cold_s")
    assert ga is not None and gb is not None
    # With large latencies the cushion barely moves the ratios, so the two
    # systems score the same within a small relative tolerance.
    assert abs(ga - gb) / ga < 1e-3
    expected_a = geomean(
        [
            relative_query_ratio(100.0, 100.0),
            relative_query_ratio(2000.0, 1000.0),
        ]
    )
    assert abs(ga - expected_a) < 1e-12


def test_missing_query_enters_score():
    rows = [
        {
            "name": "q1",
            "backends": {
                "a": {"ok": True, "cold_s": 1.0},
                "b": {"ok": True, "cold_s": 1.0},
            },
        },
        {
            "name": "q2",
            "backends": {
                "a": {"ok": True, "cold_s": 1.0},
                "b": {"ok": False, "cold_s": None, "error": "boom"},
            },
        },
    ]
    backends = ["a", "b"]
    ga = relative_geomean_for_backend(rows, backends, "a", "cold_s")
    gb = relative_geomean_for_backend(rows, backends, "b", "cold_s")
    assert ga == 1.0
    # b pays 2*300s on q2 against baseline 1.0s.
    pen = missing_query_penalty_s([1.0])
    expected = geomean(
        [
            relative_query_ratio(1.0, 1.0),
            relative_query_ratio(pen, 1.0),
        ]
    )
    assert abs(gb - expected) < 1e-12
    assert gb > 10.0


def main():
    test_warm_excludes_cold()
    test_relative_ratio_cushion()
    test_missing_penalty_floor()
    test_relative_geomean_two_systems()
    test_missing_query_enters_score()
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
