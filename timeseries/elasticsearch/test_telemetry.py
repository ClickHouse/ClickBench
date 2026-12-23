#!/usr/bin/env python3
"""Telemetry helpers.

Run: python3 elasticsearch/test_telemetry.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from telemetry import cpu_delta, dimensions_routing, es_delta, failure_store_docs


def test_dimensions_routing():
    doc = {
        "indices": {
            ".ds-metrics-bench.prometheus-default-000001": {
                "defaults": {
                    "index.mode": "time_series",
                    "index.routing_path": ["host", "job"],
                },
                "settings": {"index.number_of_shards": "6"},
            }
        }
    }
    out = dimensions_routing(doc)
    row = out["backing_indices"][0]
    assert row["mode"] == "time_series"
    assert row["routing_path"] == ["host", "job"]
    assert row["number_of_shards"] == "6"


def test_failure_store_docs():
    assert failure_store_docs({}) == 0
    assert (
        failure_store_docs(
            {"data_streams": [{"failure_store": {"stats": {"document_count": 3}}}]}
        )
        == 3
    )


def test_cpu_and_es_delta():
    before = {"cpu": {"user": 10, "system": 5, "idle": 80, "iowait": 5, "total": 100}}
    after = {"cpu": {"user": 20, "system": 10, "idle": 160, "iowait": 10, "total": 200}}
    d = cpu_delta(before, after)
    assert abs(d["user"] - 0.1) < 1e-9
    assert abs(d["iowait"] - 0.05) < 1e-9

    def nodes(heap, young_ms, combined, rejected):
        return {
            "nodes": {
                "n1": {
                    "jvm": {
                        "mem": {"heap_used_in_bytes": heap, "heap_max_in_bytes": 1000},
                        "gc": {
                            "collectors": {
                                "young": {
                                    "collection_time_in_millis": young_ms,
                                    "collection_count": 1,
                                },
                                "old": {
                                    "collection_time_in_millis": 0,
                                    "collection_count": 0,
                                },
                            }
                        },
                    },
                    "thread_pool": {
                        "write": {
                            "completed": 10,
                            "rejected": rejected,
                            "queue": 0,
                            "active": 1,
                        }
                    },
                    "indexing_pressure": {
                        "memory": {
                            "current": {
                                "combined_coordinating_and_primary_in_bytes": combined
                            },
                            "limit_in_bytes": 500,
                            "total": {
                                "coordinating_rejections": rejected,
                                "primary_rejections": 0,
                                "primary_in_bytes": combined,
                            },
                        }
                    },
                    "indices": {
                        "merges": {
                            "total_time_in_millis": 40,
                            "total_throttled_time_in_millis": 2,
                        },
                        "segments": {"count": 6},
                    },
                }
            }
        }

    ed = es_delta({"nodes": nodes(10, 1, 1, 0)}, {"nodes": nodes(20, 5, 9, 2)})
    assert ed["gc_young_time_ms"] == 4
    assert ed["indexing_pressure_current_bytes"] == 9
    assert ed["write_rejected"] == 2
    assert ed["indexing_pressure_coordinating_rejections"] == 2


def main() -> int:
    test_dimensions_routing()
    test_failure_store_docs()
    test_cpu_and_es_delta()
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
