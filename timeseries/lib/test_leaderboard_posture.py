#!/usr/bin/env python3
"""Assertions for the leaderboard query-posture wording.

Run: python3 -m lib.test_leaderboard_posture
"""

from __future__ import annotations

from lib.compare import (
    TRUE_COLD_POSTURE,
    render_leaderboard_md,
)


RESTART_CLAIM = "after the complete topology restart"


def make_board(posture):
    return {
        "machine": "m7g-4xlarge",
        "size": "L",
        "scale": 64,
        "days": 30,
        "total_samples": 427649433600,
        "reference": "victoriametrics-cluster",
        "common_ok_queries": ["c01"],
        "query_posture": posture,
        "systems": [
            {
                "rank": 1,
                "backend": "victoriametrics-cluster",
                "date": "2026-08-21",
                "relative_cold": 1.0,
                "relative_warm": 1.0,
                "geomean_cold_ms": 12.0,
                "geomean_warm_ms": 8.0,
                "samples_per_sec": 1000,
                "bytes_per_sample": 1.7,
                "promql_ok": 40,
                "promql_total": 40,
                "storage_accounting": "vm_data_dir",
            }
        ],
    }

def test_true_cold_board_claims_restart():
    md = render_leaderboard_md(make_board(TRUE_COLD_POSTURE))
    assert RESTART_CLAIM in md


def main():
    test_true_cold_board_claims_restart()
    print("ok")


if __name__ == "__main__":
    main()
