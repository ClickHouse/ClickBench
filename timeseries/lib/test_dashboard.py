#!/usr/bin/env python3
"""Dashboard payload and size-catalog helpers.

Run: python3 -m lib.test_dashboard
"""

from __future__ import annotations

import json
import os
import sys
import tempfile

from lib.compare import (
    catalog_entry_from_board,
    discover_published_sizes,
    render_dashboard,
    render_leaderboard,
    software_version,
    write_sizes_catalog,
)


def _row(name, horizon, a_ok=True, b_ok=True, a_err=None, b_err=None):
    return {
        "name": name,
        "horizon": horizon,
        "type": "instant",
        "source": "https://example.test/" + name,
        "backends": {
            "a": {
                "ok": a_ok,
                "error": a_err,
                "cold_s": 1.0 if a_ok else None,
                "warm_s": 0.5 if a_ok else None,
                "match": True if a_ok else None,
            },
            "b": {
                "ok": b_ok,
                "error": b_err,
                "cold_s": 2.0 if b_ok else None,
                "warm_s": 1.0 if b_ok else None,
                "match": True if b_ok else None,
            },
        },
    }


def test_dashboard_includes_errors_and_metadata():
    results = [
        (
            "a",
            "/repo/a/results/L/20260815/c6a-4xlarge.json",
            {
                "machine": "c6a-4xlarge",
                "host": {
                    "instance_type": "c6a.4xlarge",
                    "volume_gib": 750,
                    "iops": 12000,
                    "throughput_mibps": 1000,
                },
                "scale_size": "L",
                "scale": 64,
                "days": 30,
                "total_samples": 100,
                "date": "2026-08-15",
                "load_time_s": 10,
                "samples_per_sec": 50,
                "data_size_bytes": 200,
                "storage_accounting": "a_dir",
            },
        ),
        (
            "b",
            "/repo/b/results/L/20260815/c6a-4xlarge.json",
            {
                "machine": "c6a-4xlarge",
                "scale_size": "L",
                "scale": 64,
                "days": 30,
                "total_samples": 100,
                "date": "2026-08-15",
                "load_time_s": 12,
                "samples_per_sec": 40,
                "data_size_bytes": 300,
                "storage_accounting": "b_dir",
            },
        ),
    ]
    rows = [
        _row("q_ok", "rule"),
        _row("q_missing", "stat", b_ok=False, b_err="missing from results"),
        _row("q_err", "30m", a_ok=False, a_err="timeout"),
    ]
    board = render_leaderboard(results, rows, "a")
    dash = render_dashboard(results, rows, board, "/repo")
    assert dash["size"] == "L"
    assert dash["machine"] == "c6a-4xlarge"
    assert dash["step"] == 15
    by_name = {q["name"]: q for q in dash["queries"]}
    assert by_name["q_ok"]["systems"]["a"]["ok"] is True
    assert by_name["q_missing"]["systems"]["b"]["ok"] is False
    assert by_name["q_missing"]["systems"]["b"]["error"] == "missing from results"
    assert by_name["q_err"]["systems"]["a"]["error"] == "timeout"
    assert by_name["q_err"]["systems"]["a"]["cold_s"] is None
    backends = {s["backend"]: s for s in dash["systems"]}
    assert backends["a"]["result"] == "a/results/L/20260815/c6a-4xlarge.json"
    assert backends["a"]["promql_ok"] == 2
    assert backends["a"]["promql_total"] == 3
    assert backends["a"]["machine"] == "c6a-4xlarge"
    assert backends["a"]["instance_type"] == "c6a.4xlarge"
    assert backends["a"]["version"] is None
    assert backends["a"]["host"]["volume_gib"] == 750


def test_software_version_parses_adapter_strings():
    assert (
        software_version("ClickHouse local version 26.9.1.431 (official build).")
        == "26.9.1.431"
    )
    assert software_version("prometheus-3.13.2") == "3.13.2"
    assert software_version("victoria-metrics-1.149.0") == "1.149.0"
    assert software_version("elasticsearch-9.5.2") == "9.5.2"
    assert software_version("26.8.1.2699") == "26.8.1.2699"
    assert software_version("/clockbench/.bin/clickhouse") is None
    assert software_version("") is None
    assert software_version(None) is None


def test_dashboard_includes_cleaned_software_version():
    results = [
        (
            "clickhouse",
            "/repo/clickhouse/results/L/20260831/m7g-4xlarge.json",
            {
                "machine": "m7g-4xlarge",
                "host": {"instance_type": "m7g.4xlarge"},
                "scale_size": "L",
                "scale": 64,
                "days": 30,
                "total_samples": 100,
                "date": "2026-08-31",
                "version": "ClickHouse local version 26.9.1.431 (official build).",
            },
        ),
        (
            "prometheus",
            "/repo/prometheus/results/L/20260827/m7g-4xlarge.json",
            {
                "machine": "m7g-4xlarge",
                "host": {"instance_type": "m7g.4xlarge"},
                "scale_size": "L",
                "scale": 64,
                "days": 30,
                "total_samples": 100,
                "date": "2026-08-27",
                "version": "prometheus-3.13.2",
            },
        ),
    ]
    rows = [_row("q_ok", "rule")]
    board = render_leaderboard(results, rows, "prometheus")
    by_backend = {s["backend"]: s for s in board["systems"]}
    assert by_backend["clickhouse"]["version"] == "26.9.1.431"
    assert (
        by_backend["clickhouse"]["image"]
        == "ClickHouse local version 26.9.1.431 (official build)."
    )
    assert by_backend["prometheus"]["version"] == "3.13.2"


def test_catalog_skips_sizes_without_dashboard():
    with tempfile.TemporaryDirectory() as tmp:
        l_dir = os.path.join(tmp, "L")
        m_dir = os.path.join(tmp, "M")
        os.makedirs(l_dir)
        os.makedirs(m_dir)
        with open(os.path.join(l_dir, "dashboard.json"), "w") as f:
            json.dump(
                {
                    "size": "L",
                    "scale": 64,
                    "step": 15,
                    "machine": "c6a-4xlarge",
                    "days": 30,
                    "total_samples": 10,
                    "systems": [{"backend": "prometheus"}],
                },
                f,
            )
        found = discover_published_sizes(tmp)
        assert [e["size"] for e in found] == ["L"]
        path, md_path, catalog = write_sizes_catalog(tmp)
        with open(path) as f:
            payload = json.load(f)
        assert payload["default"] == "L"
        assert payload["sizes"] == catalog
        with open(md_path) as f:
            text = f.read()
        assert "index.html" in text
        assert "| L |" in text
        assert "| M |" not in text


def test_catalog_entry_uses_profile_step():
    entry = catalog_entry_from_board(
        "XL",
        {"size": "XL", "scale": 128, "machine": "m7g-8xlarge", "systems": []},
        True,
    )
    assert entry["step"] == 10
    assert entry["dashboard"] == "XL/dashboard.json"
    assert entry["instance_type"] == "m7g.8xlarge"


def main():
    test_dashboard_includes_errors_and_metadata()
    test_software_version_parses_adapter_strings()
    test_dashboard_includes_cleaned_software_version()
    test_catalog_skips_sizes_without_dashboard()
    test_catalog_entry_uses_profile_step()
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
