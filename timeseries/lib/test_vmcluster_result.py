#!/usr/bin/env python3
"""Assertions for victoriametrics-cluster result helpers.

Run: python3 -m lib.test_vmcluster_result
"""

from __future__ import annotations

import json
import os
import tempfile

from lib.vmcluster_result import (
    DEFAULT_BACKEND,
    build_result,
    load_storage_bytes,
)


def test_storage_bytes_list():
    with tempfile.NamedTemporaryFile("w", delete=False) as fh:
        json.dump(
            [
                {"id": "s0", "path": "/data", "bytes": 10, "host": "10.0.0.1"},
                {"id": "s1", "path": "/data", "bytes": 15},
            ],
            fh,
        )
        path = fh.name
    try:
        total, detail = load_storage_bytes(path)
        assert total == 25
        assert detail[0]["host"] == "10.0.0.1"
        assert detail[1]["bytes"] == 15
    finally:
        os.unlink(path)


def test_build_result():
    load = {"total_samples": 50, "load_time_s": 1.5, "samples_per_sec": 33.3}
    queries = {
        "time_shift": 9,
        "query_posture": {"name": "true-cold"},
        "query_lifecycle": [{"query": "c01"}],
        "queries": [{"name": "c01"}],
    }
    res = build_result(
        load=load,
        queries=queries,
        machine="local",
        manifest={"scale": 1, "scale_size": "S", "days": 1},
        version="victoria-metrics-cluster-1.149.0",
        binary_source="https://example.invalid/cluster.tar.gz",
        run_date="2026-08-21",
        data_size_bytes=123,
        data_size_detail={"storage_data_path_bytes": 123},
        settle={"strategy": "force_flush + force_merge", "wait_s": 1, "skipped": False, "capped": False},
    )
    assert "topology" not in res
    assert res["query_posture"]["name"] == "true-cold"
    assert res["query_lifecycle"][0]["query"] == "c01"
    assert res["backend"] == DEFAULT_BACKEND
    assert res["host"]["instance_type"] == "m7g.xlarge"


def main():
    test_storage_bytes_list()
    test_build_result()
    print("ok")


if __name__ == "__main__":
    main()
