import pathlib
import re
import subprocess

import pytest

ROOT = pathlib.Path(__file__).parent.parent


def metrics(started, truncated, failed=0, compactions=359):
    return f"""# HELP prometheus_tsdb_checkpoint_creations_total Total number of checkpoint creations attempted.
prometheus_tsdb_checkpoint_creations_total {started}
prometheus_tsdb_checkpoint_creations_failed_total {failed}
prometheus_tsdb_wal_truncate_duration_seconds_sum 12.5
prometheus_tsdb_wal_truncate_duration_seconds_count {truncated}
prometheus_tsdb_compaction_populating_block 0
prometheus_tsdb_compactions_total {compactions}
"""


@pytest.mark.parametrize("text, running", [
    (metrics(2, 1), True),
    (metrics(2, 2), False),
    (metrics(2, 1, failed=1), False),
    (metrics(0, 0), False),
    ("", False),
])
def test_checkpointing(text, running):
    command = f"source {ROOT}/lib/bench_common.sh; bench_prometheus_checkpointing"
    assert (subprocess.run(["bash", "-c", command], input=text, text=True).returncode == 0) == running


@pytest.mark.parametrize("system", ["prometheus", "thanos"])
@pytest.mark.parametrize("cap, checkpoint_s, waited, capped", [
    (10800, 0, 300, 0),
    (10800, 2000, 2295, 0),  # Then a full quiet window.
    (1000, 2000, 2025, 1),  # Past the cap, but only until the checkpoint ends.
    (0, 2000, 0, 0),
])
def test_settle_waits_for_a_checkpoint(tmp_path, system, cap, checkpoint_s, waited, capped):
    """Run the compaction wait of the adapter on a simulated clock."""
    text = (ROOT / system / "benchmark.sh").read_text()
    loop = re.search(r'\nQUIET_TARGET_S=.*?\nCOMPACTIONS_AT_QUERY=', text, re.S).group()
    (tmp_path / "running").write_text(metrics(2, 1))
    (tmp_path / "done").write_text(metrics(2, 2))
    script = f"""set -euo pipefail
source {ROOT}/lib/bench_common.sh
NOW=0 SETTLE_T0=0 SETTLE_WAIT_S=0 SETTLE_CAPPED=0 SETTLE_MAX_S={cap} PORT=1 PROM_PORT=1
date() {{ echo "$NOW"; }}
sleep() {{ NOW=$(( NOW + $1 )); }}
curl() {{ if (( NOW < {checkpoint_s} )); then cat {tmp_path}/running; else cat {tmp_path}/done; fi; }}
{loop}
echo "$SETTLE_WAIT_S $SETTLE_CAPPED"
"""
    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True)
    assert result.stdout.split() == [str(waited), str(capped)]
