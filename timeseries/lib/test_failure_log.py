import pathlib
import subprocess

import pytest

ROOT = pathlib.Path(__file__).parent.parent
SYSTEMS = sorted(p.parent.name for p in ROOT.glob("*/benchmark.sh") if "cleanup()" in p.read_text())


def run(tmp_path, command):
    """Run command in an adapter-like script whose cleanup stops a server."""
    (tmp_path / "logs").mkdir()
    (tmp_path / "server.log").write_text("".join(f"line {i}\n" for i in range(300)))
    (tmp_path / "logs" / "inner.log").write_text("inner\n")
    (tmp_path / "empty.log").touch()
    script = f"""set -euo pipefail
source {ROOT}/lib/bench_common.sh
journalctl() {{ case "$*" in *earlyoom*) echo "sending SIGTERM to process 7";; *) return 1;; esac; }}
cleanup() {{
  local status=$?
  echo "stopping" >> {tmp_path}/server.log
  bench_log_failure "$status" {tmp_path}
  return 0
}}
trap cleanup EXIT
{command}
"""
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True)


def test_failure_shows_the_logs_and_keeps_the_status(tmp_path):
    result = run(tmp_path, "(exit 4)")
    assert result.returncode == 4
    assert "end of server.log" in result.stderr and "end of inner.log" in result.stderr
    assert "empty.log" not in result.stderr
    assert "line 299\nstopping\n" in result.stderr
    assert "line 100\n" not in result.stderr
    assert "sending SIGTERM to process 7" in result.stderr


def test_success_shows_nothing(tmp_path):
    result = run(tmp_path, "true")
    assert (result.returncode, result.stderr) == (0, "")


@pytest.mark.parametrize("system", SYSTEMS)
def test_every_adapter_reports_before_it_deletes(system):
    text = (ROOT / system / "benchmark.sh").read_text()
    body = text[text.index("\ncleanup() {"):]
    body = body[:body.index("\n}\n")]
    assert body.splitlines()[2] == "  local status=$?"
    assert body.index("wait" if "wait " in body else "kill") < body.index("bench_log_failure") < body.index("rm -rf")
