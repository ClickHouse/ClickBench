import os
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
COMMON = ROOT / "lib" / "bench_common.sh"


def run_common(command, env=None):
    process_env = os.environ.copy()
    process_env.update(env or {})
    return subprocess.run(
        ["bash", "-c", f"source {COMMON!s}; {command}"],
        check=True,
        capture_output=True,
        text=True,
        env=process_env,
    ).stdout.strip()


def test_xxl_single_host_defaults():
    values = run_common(
        'printf "%s\\n" '
        '"$(bench_single_host_load_connections XXL)" '
        '"$(bench_single_host_load_pace_ms XXL)" '
        '"$(bench_single_host_query_timeout XXL)" '
        '"$(bench_single_host_query_max_samples XXL)" '
        '"$(bench_single_host_settle_max_s XXL)"'
    ).splitlines()
    assert values == ["8", "8000", "2h", "20000000000", "21600"]


def test_non_xxl_defaults_are_unchanged():
    values = run_common(
        'printf "%s\\n" '
        '"$(bench_single_host_load_pace_ms XL)" '
        '"$(bench_single_host_query_timeout XL)" '
        '"$(bench_single_host_query_max_samples XL)" '
        '"$(bench_single_host_settle_max_s XL)"'
    ).splitlines()
    assert values == ["0", "30m", "5000000000", "10800"]


def test_prometheus_keeps_up_at_xl():
    values = run_common(
        'for s in L XL XXL; do '
        'echo "$s $(bench_prometheus_load_pace_ms $s) $(bench_prometheus_wal_compression $s)"; done'
    ).splitlines()
    assert values == ["L 0 1", "XL 150 0", "XXL 8000 1"]


def test_size_letter_prefers_explicit_size(tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"scale_size": "XL"}\n')
    assert run_common(
        f'bench_size_letter "{tmp_path}"',
        {"BENCH_SIZE": "XXL", "BENCH_SIZE_PATH": "L"},
    ) == "XXL"


def test_size_letter_reads_manifest(tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"scale_size": "XXL"}\n')
    assert run_common(
        f'bench_size_letter "{tmp_path}"',
        {"BENCH_SIZE": "", "BENCH_SIZE_PATH": ""},
    ) == "XXL"


def test_adapters_apply_xxl_defaults():
    prometheus = (ROOT / "prometheus" / "benchmark.sh").read_text()
    thanos = (ROOT / "thanos" / "benchmark.sh").read_text()
    cortex = (ROOT / "cortex" / "benchmark.sh").read_text()
    mimir = (ROOT / "mimir" / "benchmark.sh").read_text()

    for script in (prometheus, thanos, cortex):
        assert 'bench_single_host_load_connections "$SIZE_LETTER"' in script
        assert '--pace-ms "$LOAD_PACE_MS"' in script
    assert 'bench_single_host_load_pace_ms "$SIZE_LETTER"' in cortex
    for script in (prometheus, thanos):
        assert 'bench_prometheus_load_pace_ms "$SIZE_LETTER"' in script
        assert 'bench_prometheus_wal_compression "$SIZE_LETTER"' in script
        assert '    "$WAL_FLAG" \\\n' in script

    assert 'BENCH_PROM_QUERY_MAX_SAMPLES' in prometheus
    assert 'BENCH_PROM_QUERY_MAX_SAMPLES' in thanos
    assert 'BENCH_CORTEX_GOMEMLIMIT_PCT:-$GOMEMLIMIT_PCT_DEFAULT' in cortex
    assert 's|1073741824|$QUERY_MSG_BYTES|g' in cortex
    assert 's|30m|$QUERY_TIMEOUT|g' in cortex
    assert 's|30m|$QUERY_TIMEOUT|g' in mimir
