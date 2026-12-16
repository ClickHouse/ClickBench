import os
import pathlib
import subprocess


ROOT = pathlib.Path(__file__).parents[1]
COMMON = ROOT / "lib" / "bench_common.sh"
HASH = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"


def _run(tmp_path, extra_env=None):
    stub = tmp_path / "clickhouse"
    stub.write_text(
        "#!/bin/bash\n"
        "echo %s\n" % HASH
    )
    stub.chmod(0o755)
    env = os.environ.copy()
    env.pop("BENCH_CH_GIT_HASH", None)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [
            "bash",
            "-c",
            f"source '{COMMON}' && bench_clickhouse_git_hash '{stub}'",
        ],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )


def test_reads_git_hash_from_binary(tmp_path):
    result = _run(tmp_path)
    assert result.stdout.strip() == HASH


def test_env_override_skips_binary(tmp_path):
    result = _run(tmp_path, {"BENCH_CH_GIT_HASH": "a" * 40})
    assert result.stdout.strip() == "a" * 40
