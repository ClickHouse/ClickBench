#!/usr/bin/env python3
"""Run-comparison payload tests.

Run: python3 -m lib.test_run_compare
"""

from __future__ import annotations

from lib.run_diff import comparison_payload, data_placement, render_md, query_rows, summarize


def _query(name, latencies=None, error=None, source=None):
    return {
        "name": name,
        "latencies": latencies or [],
        "error": error,
        "source": source,
    }


def _run(date, queries, **values):
    data = {
        "date": date,
        "version": values.pop("version", date),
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
    data.update(values)
    return data


def test_payload_uses_run_diff_ratios_and_metadata():
    previous = _run(
        "2026-08-01",
        [_query("s01_stat", [2.0, 1.0], source="https://example.test/query")],
    )
    current = _run("2026-08-02", [_query("s01_stat", [1.0, 0.5])])
    payload = comparison_payload("example", "c6a-4xlarge", previous, current)

    assert payload["system"] == "example"
    assert payload["previous"]["date"] == "2026-08-01"
    assert payload["current"]["promql_ok"] == 1
    assert payload["previous"]["bytes_per_sample"] == 2
    assert payload["rows"][0]["source"] == "https://example.test/query"
    assert payload["rows"][0]["cold_slowdown"] == 0.5
    assert payload["rows"][0]["warm_slowdown"] == 0.5
    assert payload["summary"]["overall"]["combined_slowdown"] == 0.5


def test_payload_preserves_suite_and_error_transitions():
    previous = _run(
        "2026-08-01",
        [
            _query("old_only", [1.0, 0.5]),
            _query("newly_passing", error="previous failure"),
            _query("newly_failing", [1.0, 0.5]),
        ],
    )
    current = _run(
        "2026-08-02",
        [
            _query("new_only", [1.0, 0.5]),
            _query("newly_passing", [1.0, 0.5]),
            _query("newly_failing", error="current failure"),
        ],
    )
    payload = comparison_payload("example", "c6a-4xlarge", previous, current)
    rows = {row["query"]: row for row in payload["rows"]}

    assert rows["old_only"]["cur_missing"]
    assert rows["new_only"]["prev_missing"]
    assert rows["newly_passing"]["prev_error"] == "previous failure"
    assert rows["newly_failing"]["cur_error"] == "current failure"
    assert payload["previous"]["promql_ok"] == 2
    assert payload["current"]["promql_ok"] == 2


def test_cross_posture_diff_is_flagged_not_comparable():
    # near-now shift (large time_shift_s) vs time-travel (shift 0): the two
    # postures are not like-for-like and must not be reported as a slowdown.
    previous = _run("2026-08-27", [_query("s01_stat", [2.0, 1.0])], time_shift_s=81000000)
    current = _run("2026-08-28", [_query("s01_stat", [1.0, 0.5])], time_travel=True, time_shift_s=0)
    payload = comparison_payload("clickhouse", "m7g-8xlarge", previous, current)
    assert payload["comparable"] is False
    assert payload["previous"]["data_placement"] == "near-now-shift"
    assert payload["current"]["data_placement"] == "time-travel"
    md = render_md(
        "clickhouse", "m7g-8xlarge", previous, current,
        query_rows(previous, current), summarize(query_rows(previous, current)),
    )
    assert "Not comparable" in md
    # the per-query and geomean slowdown tables are omitted after the notice
    assert "geomean slowdown vs previous" not in md
    assert "| cold |" not in md


def test_same_posture_diff_is_comparable():
    previous = _run("2026-08-28", [_query("s01_stat", [2.0, 1.0])], time_travel=True, time_shift_s=0)
    current = _run("2026-08-31", [_query("s01_stat", [1.0, 0.5])], time_travel=True, time_shift_s=0)
    payload = comparison_payload("clickhouse", "m7g-8xlarge", previous, current)
    assert payload["comparable"] is True
    assert payload["rows"][0]["cold_slowdown"] == 0.5


def test_data_placement_derivation():
    assert data_placement({"time_shift_s": 81000000}) == "near-now-shift"
    assert data_placement({"time_shift_s": 0}) == "time-travel"
    assert data_placement({"time_travel": True, "time_shift_s": 0}) == "time-travel"
    assert data_placement({"time_travel": False, "time_shift_s": 0}) == "near-now-shift"
    assert data_placement({}) == "unknown"


if __name__ == "__main__":
    test_payload_uses_run_diff_ratios_and_metadata()
    test_payload_preserves_suite_and_error_transitions()
    test_cross_posture_diff_is_flagged_not_comparable()
    test_same_posture_diff_is_comparable()
    test_data_placement_derivation()
    print("ok")
