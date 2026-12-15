#!/usr/bin/env python3
"""Site build from adapter result JSON files.

Run: python3 -m lib.test_site_build
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile

from lib.compare import (
    board_machines,
    build_matrix,
    discover_results,
    entry_backend,
    render_dashboard,
    render_leaderboard,
    resolve_board_machine,
)
from lib.scale_size import load_size_config
from lib.site_build import SITE_FILES, build_site, copy_site_sources


def test_copy_site_sources():
    root = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    with tempfile.TemporaryDirectory() as tmp:
        copied = copy_site_sources(root, tmp)
        names = {os.path.basename(p) for p in copied}
        for required in ("index.html", "app.js", "styles.css", "compare.html", "compare.js"):
            assert required in names, required
            assert os.path.isfile(os.path.join(tmp, required))


def _site_root(tmp):
    """A root with the site sources and the query suite, and no results."""
    repo = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    root = os.path.join(tmp, "root")
    os.makedirs(root)
    for name in SITE_FILES + ("queries.promql",):
        shutil.copy2(os.path.join(repo, name), os.path.join(root, name))
    return root


def _write_board_run(root, backend, size, cold):
    """A result of `backend` on the board machine of `size`."""
    cfg = load_size_config(size)
    day = os.path.join(root, backend, "results", size, "20260301")
    os.makedirs(day, exist_ok=True)
    payload = {
        "machine": cfg["machine"],
        "scale_size": size,
        "scale": cfg["scale"],
        "step": cfg["step"],
        "days": 30,
        "total_samples": 100,
        "date": "2026-03-01",
        "load_time_s": 10,
        "samples_per_sec": 50,
        "data_size_bytes": 200,
        "storage_accounting": f"{backend}_dir",
        "queries": [
            {
                "name": "r01_select_pod_info",
                "type": "instant",
                "horizon": "rule",
                "source": "https://example.test/r01",
                "latencies": [cold, cold / 2, cold / 2],
            }
        ],
    }
    with open(os.path.join(day, f"{cfg['machine']}.json"), "w") as f:
        json.dump(payload, f)


def test_build_site_writes_dashboard_for_present_sizes():
    with tempfile.TemporaryDirectory() as tmp:
        root = _site_root(tmp)
        for size in ("L", "XXL"):
            for backend, cold in (("prometheus", 1.0), ("mimir", 2.0)):
                _write_board_run(root, backend, size, cold)
        out = os.path.join(tmp, "out")
        written, catalog = build_site(root, out)
        assert os.path.isfile(os.path.join(out, "index.html"))
        assert os.path.isfile(os.path.join(out, "sizes.json"))
        assert os.path.isfile(os.path.join(out, ".nojekyll"))
        with open(os.path.join(out, "sizes.json")) as f:
            payload = json.load(f)
        assert payload["default"] == "L"
        published = {e["size"] for e in payload["sizes"]}
        assert published == {e["size"] for e in catalog}
        assert published == {"L", "XXL"}
        for e in catalog:
            dash = os.path.join(out, e["dashboard"])
            assert os.path.isfile(dash), dash
            cfg = load_size_config(e["size"])
            assert e["machine"] == cfg["machine"]
            assert e["instance_type"] == cfg["instance_type"]
            assert e["machines"] == [cfg["machine"]]
            with open(dash) as f:
                board = json.load(f)
            assert board["machines"] == e["machines"]
            backends = [s["backend"] for s in board["systems"]]
            assert sorted(backends) == ["mimir", "prometheus"], e["size"]
            for system in board["systems"]:
                assert system["backend"] == entry_backend(system["entry"])
                for query in board["queries"]:
                    assert system["entry"] in query["systems"]
            by_name = {q["name"]: q for q in board["queries"]}
            assert by_name["r01_select_pod_info"]["series_matched"] == 10 * cfg["scale"]
        assert written


def test_build_site_with_no_results_publishes_no_size():
    with tempfile.TemporaryDirectory() as tmp:
        root = _site_root(tmp)
        out = os.path.join(tmp, "out")
        _written, catalog = build_site(root, out)
        assert catalog == []
        with open(os.path.join(out, "sizes.json")) as f:
            assert json.load(f) == {"default": "L", "sizes": []}


def test_resolve_board_machine_keeps_the_newest_round_until_the_new_one_lands():
    with tempfile.TemporaryDirectory() as tmp:
        runs = (
            ("prometheus", "20260101", "c6a-4xlarge"),
            ("prometheus", "20260201", "r6a-4xlarge"),
            ("mimir", "20260201", "r6a-4xlarge"),
        )
        for backend, date, machine in runs:
            day = os.path.join(tmp, backend, "results", "L", date)
            os.makedirs(day, exist_ok=True)
            with open(os.path.join(day, f"{machine}.json"), "w") as f:
                json.dump({"machine": machine}, f)
        assert resolve_board_machine(tmp, "L", "m7g-4xlarge") == "r6a-4xlarge"
        assert resolve_board_machine(tmp, "L", "c6a-4xlarge") == "c6a-4xlarge"
        assert resolve_board_machine(tmp, "XL", "m7g-8xlarge") == "m7g-8xlarge"


def _write_run(root, backend, size, date, machine, cold):
    day = os.path.join(root, backend, "results", size, date)
    os.makedirs(day, exist_ok=True)
    payload = {
        "machine": machine,
        "scale_size": size,
        "scale": 64,
        "step": 15,
        "days": 30,
        "total_samples": 100,
        "date": f"{date[:4]}-{date[4:6]}-{date[6:]}",
        "load_time_s": 10,
        "samples_per_sec": 50,
        "data_size_bytes": 200,
        "storage_accounting": f"{backend}_dir",
        "queries": [
            {
                "name": "q_one",
                "type": "instant",
                "horizon": "1h",
                "source": "https://example.test/q_one",
                "latencies": [cold, cold / 2, cold / 2],
            }
        ],
    }
    with open(os.path.join(day, f"{machine}.json"), "w") as f:
        json.dump(payload, f)


def test_board_machines_pairs_new_hardware_with_the_previous_round():
    with tempfile.TemporaryDirectory() as tmp:
        _write_run(tmp, "prometheus", "L", "20260301", "m7g-4xlarge", 1.0)
        for backend in ("prometheus", "mimir", "thanos"):
            _write_run(tmp, backend, "L", "20260201", "c6a-4xlarge", 2.0)
        for backend in ("prometheus", "mimir"):
            _write_run(tmp, backend, "L", "20260101", "r6a-4xlarge", 3.0)
        assert board_machines(tmp, "L", "m7g-4xlarge") == [
            "m7g-4xlarge",
            "c6a-4xlarge",
        ]
        assert board_machines(tmp, "L", "m7g-16xlarge") == ["c6a-4xlarge"]


def test_board_machines_ignores_a_label_with_one_system():
    with tempfile.TemporaryDirectory() as tmp:
        for backend in ("prometheus", "mimir", "thanos"):
            _write_run(tmp, backend, "S", "20260301", "m7g-xlarge", 1.0)
        _write_run(tmp, "prometheus", "S", "20260301", "local-smoke", 9.0)
        assert board_machines(tmp, "S", "m7g-xlarge") == ["m7g-xlarge"]


def test_mixed_machine_board_ranks_both_rounds_in_one_list():
    with tempfile.TemporaryDirectory() as tmp:
        _write_run(tmp, "prometheus", "L", "20260301", "m7g-4xlarge", 1.0)
        for backend, cold in (("prometheus", 2.0), ("mimir", 4.0), ("thanos", 8.0)):
            _write_run(tmp, backend, "L", "20260201", "c6a-4xlarge", cold)
        machines = board_machines(tmp, "L", "m7g-4xlarge")
        results = discover_results(tmp, machines, "L")
        assert [entry for entry, _path, _data in results] == [
            "prometheus@m7g-4xlarge",
            "mimir@c6a-4xlarge",
            "thanos@c6a-4xlarge",
        ]
        rows, _errors, _mismatches, _cross, ref_name = build_matrix(results, 1e-6, 1e-9)
        assert ref_name == "prometheus@m7g-4xlarge"
        board = render_leaderboard(results, rows, ref_name)
        assert board["machine"] == "m7g-4xlarge"
        assert board["machines"] == ["m7g-4xlarge", "c6a-4xlarge"]
        ranked = [(s["rank"], s["entry"], s["backend"]) for s in board["systems"]]
        assert ranked == [
            (1, "prometheus@m7g-4xlarge", "prometheus"),
            (2, "mimir@c6a-4xlarge", "mimir"),
            (3, "thanos@c6a-4xlarge", "thanos"),
        ]
        assert board["systems"][0]["relative_cold"] == 1.0
        assert board["systems"][1]["relative_cold"] > 1.0
        dash = render_dashboard(results, rows, board, tmp)
        assert dash["machines"] == ["m7g-4xlarge", "c6a-4xlarge"]
        cells = dash["queries"][0]["systems"]
        assert sorted(cells) == [
            "mimir@c6a-4xlarge",
            "prometheus@m7g-4xlarge",
            "thanos@c6a-4xlarge",
        ]
        assert cells["prometheus@m7g-4xlarge"]["cold_s"] == 1.0
        assert cells["mimir@c6a-4xlarge"]["cold_s"] == 4.0
        by_entry = {s["entry"]: s for s in dash["systems"]}
        assert (
            by_entry["mimir@c6a-4xlarge"]["result"]
            == "mimir/results/L/20260201/c6a-4xlarge.json"
        )


def test_a_system_on_the_new_machine_drops_its_previous_entry():
    with tempfile.TemporaryDirectory() as tmp:
        for backend in ("prometheus", "mimir", "thanos"):
            _write_run(tmp, backend, "L", "20260201", "c6a-4xlarge", 2.0)
        for backend in ("prometheus", "mimir"):
            _write_run(tmp, backend, "L", "20260301", "m7g-4xlarge", 1.0)
        machines = board_machines(tmp, "L", "m7g-4xlarge")
        results = discover_results(tmp, machines, "L")
        assert [entry for entry, _path, _data in results] == [
            "prometheus@m7g-4xlarge",
            "mimir@m7g-4xlarge",
            "thanos@c6a-4xlarge",
        ]
        # The last system moves: the previous machine leaves the board with it.
        _write_run(tmp, "thanos", "L", "20260301", "m7g-4xlarge", 1.0)
        results = discover_results(tmp, board_machines(tmp, "L", "m7g-4xlarge"), "L")
        board = render_leaderboard(
            results, build_matrix(results, 1e-6, 1e-9)[0], results[0][0]
        )
        assert board["machines"] == ["m7g-4xlarge"]


def test_single_machine_board_keeps_bare_system_names():
    with tempfile.TemporaryDirectory() as tmp:
        for backend in ("prometheus", "mimir"):
            _write_run(tmp, backend, "L", "20260201", "c6a-4xlarge", 2.0)
        results = discover_results(tmp, ["c6a-4xlarge"], "L")
        assert [entry for entry, _path, _data in results] == ["prometheus", "mimir"]
        assert discover_results(tmp, "c6a-4xlarge", "L") == results


def main():
    test_copy_site_sources()
    test_resolve_board_machine_keeps_the_newest_round_until_the_new_one_lands()
    test_board_machines_pairs_new_hardware_with_the_previous_round()
    test_board_machines_ignores_a_label_with_one_system()
    test_mixed_machine_board_ranks_both_rounds_in_one_list()
    test_single_machine_board_keeps_bare_system_names()
    test_build_site_writes_dashboard_for_present_sizes()
    test_build_site_with_no_results_publishes_no_size()
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
