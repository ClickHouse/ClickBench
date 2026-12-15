import json
import os
import pathlib
import shutil
import subprocess


ROOT = pathlib.Path(__file__).parents[1]
RESULT_PATH = "victoriametrics-single/results/S/20260827/m7g-xlarge.json"


def prepare_root(tmp_path):
    tools = tmp_path / "tools"
    tools.mkdir()
    shutil.copy(ROOT / "tools" / "fetch-run-results.sh", tools)
    adapter = tmp_path / "victoriametrics-single"
    adapter.mkdir()
    (adapter / "benchmark.sh").write_text("#!/bin/bash\n")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    client = bin_dir / "clickhouse-client"
    client.write_text(
        """#!/bin/bash
printf '%s\\n' "$*" >> "$QUERY_LOG"
printf '%s\\n' '{"backend":"victoriametrics-single","queries":[{"name":"q"}],"kind":"timeseries-benchmark","path":"victoriametrics-single/results/S/20260827/m7g-xlarge.json"}'
"""
    )
    client.chmod(0o755)
    return bin_dir


def test_fetches_one_exact_result_path(tmp_path):
    bin_dir = prepare_root(tmp_path)
    query_log = tmp_path / "queries.log"
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "QUERY_LOG": str(query_log),
            "RESULT_PATH": RESULT_PATH,
            "SINCE_HOURS": "6",
        }
    )

    subprocess.run(
        ["bash", "tools/fetch-run-results.sh"],
        cwd=tmp_path,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    result = json.loads((tmp_path / RESULT_PATH).read_text())
    assert result["backend"] == "victoriametrics-single"
    assert "kind" not in result
    assert "path" not in result
    queries = query_log.read_text()
    assert "argMax(content, time)" in queries
    assert RESULT_PATH in queries
    assert "FROM sink.data" in queries
    assert "JSONExtractString(content, 'kind') = 'timeseries-benchmark'" in queries
    assert "SELECT DISTINCT" not in queries


def test_rejects_invalid_result_path_before_query(tmp_path):
    bin_dir = prepare_root(tmp_path)
    query_log = tmp_path / "queries.log"
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "QUERY_LOG": str(query_log),
            "RESULT_PATH": "../result.json",
        }
    )

    result = subprocess.run(
        ["bash", "tools/fetch-run-results.sh"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert "not a valid per-system result path" in result.stderr
    assert not query_log.exists()


def test_rejects_report_path_before_query(tmp_path):
    bin_dir = prepare_root(tmp_path)
    query_log = tmp_path / "queries.log"
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "QUERY_LOG": str(query_log),
            "RESULT_PATH": "reports/pr-116932-abc/clickhouse/results/S/20260909/m7g-xlarge.json",
        }
    )

    result = subprocess.run(
        ["bash", "tools/fetch-run-results.sh"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert "not a valid per-system result path" in result.stderr
    assert not query_log.exists()
