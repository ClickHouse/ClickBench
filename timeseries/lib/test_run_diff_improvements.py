#!/usr/bin/env python3
"""Improvement-list tests for the run diff.

Run: python3 -m lib.test_run_diff_improvements
"""

from __future__ import annotations

from lib.run_diff import improvements, query_rows, render_md, summarize


def _query(name, latencies=None, error=None):
    return {"name": name, "latencies": latencies or [], "error": error}


def _run(date, queries):
    return {
        "date": date,
        "version": date,
        "machine": "c6a-4xlarge",
        "scale": 64,
        "days": 30,
        "step": 15,
        "total_samples": 100,
        "load_time_s": 10,
        "samples_per_sec": 10,
        "data_size_bytes": 200,
        "queries": queries,
    }


def _rows(previous_latencies, current_latencies):
    previous = _run(
        "2026-08-01",
        [_query(name, lat) for name, lat in previous_latencies.items()],
    )
    current = _run(
        "2026-08-02",
        [_query(name, lat) for name, lat in current_latencies.items()],
    )
    return previous, current, query_rows(previous, current)


def test_improvements_keep_only_queries_at_or_below_the_threshold():
    _p, _c, rows = _rows(
        {
            "s01_much_faster": [10.0, 10.0],
            "s02_at_threshold": [1.0, 1.0],
            "s03_unchanged": [1.0, 1.0],
            "s04_slower": [1.0, 1.0],
        },
        {
            "s01_much_faster": [1.0, 1.0],
            "s02_at_threshold": [0.8, 0.8],
            "s03_unchanged": [1.0, 1.0],
            "s04_slower": [2.0, 2.0],
        },
    )
    found = improvements(rows)
    names = [w["query"] for w in found]

    assert names == [
        "s01_much_faster",
        "s01_much_faster",
        "s02_at_threshold",
        "s02_at_threshold",
    ]
    assert {w["posture"] for w in found} == {"cold", "warm"}
    assert found[0]["slowdown"] == 0.1
    assert found[-1]["slowdown"] == 0.8
    assert found[0]["prev_ms"] == 10000.0
    assert found[0]["cur_ms"] == 1000.0


def test_improvements_skip_errored_and_missing_queries():
    previous = _run(
        "2026-08-01",
        [_query("s01_new_pass", error="previous failure"), _query("s02_gone", [10.0, 10.0])],
    )
    current = _run("2026-08-02", [_query("s01_new_pass", [1.0, 1.0])])

    assert improvements(query_rows(previous, current)) == []


def test_render_states_when_no_query_reached_the_threshold():
    previous, current, rows = _rows(
        {"s01_slower": [1.0, 1.0]}, {"s01_slower": [2.0, 2.0]}
    )
    doc = render_md("example", "c6a-4xlarge", previous, current, rows, summarize(rows))

    assert "## Queries with at least 20% lower latency" in doc
    assert "No query reached 20% lower latency" in doc


def test_render_lists_each_improved_query_and_posture():
    previous, current, rows = _rows(
        {"s01_faster": [10.0, 10.0]}, {"s01_faster": [1.0, 1.0]}
    )
    doc = render_md("example", "c6a-4xlarge", previous, current, rows, summarize(rows))
    listed = [line for line in doc.splitlines() if line.startswith("| `s01_faster`")]

    assert len(listed) == 3
    assert any("| cold |" in line for line in listed)
    assert any("| warm |" in line for line in listed)


if __name__ == "__main__":
    test_improvements_keep_only_queries_at_or_below_the_threshold()
    test_improvements_skip_errored_and_missing_queries()
    test_render_states_when_no_query_reached_the_threshold()
    test_render_lists_each_improved_query_and_posture()
    print("ok")
