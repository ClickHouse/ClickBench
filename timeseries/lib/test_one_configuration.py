"""Every size runs with the same configuration: no adapter may look at the size."""
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ADAPTERS = sorted(ROOT.glob("*/benchmark.sh"))
SIZE_LOOKUP = re.compile(r"BENCH_SIZE\b|BENCH_SIZE_PATH|BENCH_SCALE|SIZE_LETTER|scale_size\"\) or")


@pytest.mark.parametrize("script", ADAPTERS, ids=lambda p: p.parent.name)
def test_adapter_does_not_depend_on_the_size(script):
    lines = [
        line
        for line in script.read_text().splitlines()
        if SIZE_LOOKUP.search(line) and not line.lstrip().startswith("#")
    ]
    assert lines == []


def test_prometheus_systems_wait_for_the_head():
    for name in ("prometheus", "thanos"):
        script = (ROOT / name / "benchmark.sh").read_text()
        assert "--head-metrics-url" in script
        assert '--max-skew-minutes "$BENCH_PROM_HEAD_MAX_SKEW_MIN"' in script
        assert '    "$WAL_FLAG" \\\n' in script


def test_limits_reach_the_committed_configs():
    for name, message_size in (("cortex", "1073741824"), ("mimir", "314572800")):
        script = (ROOT / name / "benchmark.sh").read_text()
        assert f"s|{message_size}|$QUERY_MSG_BYTES|g" in script
        assert "s|30m|$QUERY_TIMEOUT|g" in script


def test_victoriametrics_gets_the_shared_query_timeout():
    for name in ("victoriametrics-single", "victoriametrics-cluster"):
        script = (ROOT / name / "benchmark.sh").read_text()
        assert "${BENCH_VM_QUERY_TIMEOUT:-$BENCH_QUERY_TIMEOUT_DEFAULT}" in script
        assert '-search.maxQueryDuration="$QUERY_TIMEOUT"' in script


def test_ingest_connections_follow_the_cores():
    for cpus, expected in ((2, "1"), (8, "2"), (16, "4"), (32, "8"), (64, "8")):
        out = subprocess.run(
            [
                "bash",
                "-c",
                f"source {ROOT / 'lib' / 'bench_common.sh'}; bench_host_cpus() {{ echo {cpus}; }}; bench_ingest_connections",
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        assert out == expected
