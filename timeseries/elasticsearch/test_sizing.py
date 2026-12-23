#!/usr/bin/env python3
"""Shard and query-heap sizing.

Run: python3 -m elasticsearch.test_sizing
"""

from __future__ import annotations

import io
import sys
from contextlib import redirect_stdout

from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sizing import main, query_heap_g, shard_count


def test_shard_count_s_m_l_xl_xxl():
    assert shard_count(1_116_000_000, 200_000_000, 4, 512, 4) == 6
    assert shard_count(35_700_000_000, 200_000_000, 4, 512, 8) == 32
    assert shard_count(71_406_489_600, 200_000_000, 4, 512, 16) == 64
    assert shard_count(213_941_606_400, 200_000_000, 4, 512, 32) == 128
    assert shard_count(427_883_212_800, 200_000_000, 4, 512, 64) == 256


def test_shard_count_cpu_cap_beats_docs_target():
    assert shard_count(10**12, 200_000_000, 4, 512, 64) == 256
    assert shard_count(1, 200_000_000, 4, 512, 4) == 1


def test_query_heap_g():
    assert query_heap_g(0) is None
    assert query_heap_g(16 * 1048576) == 12
    assert query_heap_g(32 * 1048576) == 24
    assert query_heap_g(64 * 1048576) == 30
    assert query_heap_g(128 * 1048576) == 64
    assert query_heap_g(256 * 1048576) == 128


def test_cli():
    out = io.StringIO()
    with redirect_stdout(out):
        assert main(["shards", "1116000000", "200000000", "4", "512", "4"]) == 0
    assert out.getvalue().strip() == "6"
    out = io.StringIO()
    with redirect_stdout(out):
        assert main(["heap", str(128 * 1048576)]) == 0
    assert out.getvalue().strip() == "64g"


def main_tests() -> int:
    test_shard_count_s_m_l_xl_xxl()
    test_shard_count_cpu_cap_beats_docs_target()
    test_query_heap_g()
    test_cli()
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main_tests())
