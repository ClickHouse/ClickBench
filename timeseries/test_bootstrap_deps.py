import os
import pathlib
import shutil
import subprocess
import textwrap


ROOT = pathlib.Path(__file__).parent


def _write_fake(bin_dir: pathlib.Path, name: str, body: str) -> None:
    path = bin_dir / name
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(0o755)


def _run_bootstrap(
    tmp_path: pathlib.Path,
    *,
    apt_body: str,
    systemctl_body: str,
    python_body: str,
    extra_env: dict = None,
):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "cmd.log"
    _write_fake(
        bin_dir,
        "apt-get",
        textwrap.dedent(
            f"""\
            printf 'apt-get %s\\n' "$*" >> "$CMD_LOG"
            {apt_body}
            """
        ),
    )
    _write_fake(
        bin_dir,
        "systemctl",
        textwrap.dedent(
            f"""\
            printf 'systemctl %s\\n' "$*" >> "$CMD_LOG"
            {systemctl_body}
            """
        ),
    )
    _write_fake(
        bin_dir,
        "python3",
        textwrap.dedent(
            f"""\
            printf 'python3 %s\\n' "$*" >> "$CMD_LOG"
            {python_body}
            """
        ),
    )
    _write_fake(
        bin_dir,
        "sleep",
        'printf "sleep %s\\n" "$*" >> "$CMD_LOG"\n',
    )

    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "CMD_LOG": str(log),
            "BENCH_APT_ATTEMPTS": "3",
            "BENCH_APT_RETRY_DELAY_S": "0",
            "BENCH_APT_TIMEOUT_S": "30",
        }
    )
    if extra_env:
        env.update(extra_env)
    script = f"""
set -euo pipefail
source "{ROOT / 'lib' / 'bootstrap_deps.sh'}"
bench_install_cloud_deps
bench_verify_cloud_deps
"""
    proc = subprocess.run(
        ["bash", "-c", script],
        env=env,
        capture_output=True,
        text=True,
    )
    return proc, log.read_text() if log.exists() else ""


def test_install_retries_then_succeeds(tmp_path):
    state = tmp_path / "state"
    state.write_text("0")
    # Fail apt-get update on the first two attempts; install runs only after update succeeds.
    apt_body = textwrap.dedent(
        f"""\
        if [ "$1" = "update" ]; then
            n=$(cat "{state}")
            n=$((n + 1))
            echo "$n" > "{state}"
            if [ "$n" -lt 3 ]; then
                echo "mirror unavailable" >&2
                exit 1
            fi
        fi
        exit 0
        """
    )
    systemctl_body = "exit 0\n"
    python_body = "exit 0\n"
    proc, log = _run_bootstrap(
        tmp_path, apt_body=apt_body, systemctl_body=systemctl_body, python_body=python_body
    )
    assert proc.returncode == 0, proc.stderr
    assert log.count("apt-get update -y") == 3
    assert log.count("apt-get install -y") == 1
    assert "sleep 0" in log
    assert "systemctl enable --now earlyoom" in log
    assert "python3 -c" in log


def test_install_exhausts_retries(tmp_path):
    apt_body = 'echo "503 Service Unavailable" >&2; exit 1\n'
    systemctl_body = "exit 0\n"
    python_body = "exit 0\n"
    proc, log = _run_bootstrap(
        tmp_path, apt_body=apt_body, systemctl_body=systemctl_body, python_body=python_body
    )
    assert proc.returncode != 0
    assert log.count("apt-get update -y") == 3
    assert "python3 -c" not in log


def test_verify_rejects_missing_python_module(tmp_path):
    apt_body = "exit 0\n"
    systemctl_body = "exit 0\n"
    python_body = 'echo "ModuleNotFoundError: No module named \'snappy\'" >&2; exit 1\n'
    proc, log = _run_bootstrap(
        tmp_path, apt_body=apt_body, systemctl_body=systemctl_body, python_body=python_body
    )
    assert proc.returncode != 0
    assert "python3 -c" in log
    assert "required Python modules missing" in proc.stderr


def test_verify_rejects_inactive_earlyoom(tmp_path):
    apt_body = "exit 0\n"
    systemctl_body = textwrap.dedent(
        """\
        case "$*" in
          "enable --now earlyoom") exit 0 ;;
          "is-active --quiet earlyoom") exit 1 ;;
          *) exit 0 ;;
        esac
        """
    )
    python_body = "exit 0\n"
    proc, log = _run_bootstrap(
        tmp_path, apt_body=apt_body, systemctl_body=systemctl_body, python_body=python_body
    )
    assert proc.returncode != 0
    assert "earlyoom is not active" in proc.stderr
    assert "systemctl is-active --quiet earlyoom" in log


def test_hung_apt_is_timed_out(tmp_path):
    # Hang inside apt-get with a real sleep so `timeout` can kill it.
    apt_body = "/bin/sleep 30; exit 0\n"
    systemctl_body = "exit 0\n"
    python_body = "exit 0\n"
    proc, log = _run_bootstrap(
        tmp_path,
        apt_body=apt_body,
        systemctl_body=systemctl_body,
        python_body=python_body,
        extra_env={"BENCH_APT_TIMEOUT_S": "1", "BENCH_APT_ATTEMPTS": "2"},
    )
    assert proc.returncode != 0
    assert log.count("apt-get update -y") == 2
    assert "python3 -c" not in log


def test_rendered_cloud_init_embeds_bootstrap_and_fails_closed(tmp_path):
    shutil.copy(ROOT / "run-benchmark.sh", tmp_path)
    shutil.copy(ROOT / "cloud-init.sh.in", tmp_path)
    shutil.copytree(ROOT / "lib", tmp_path / "lib")
    shutil.copytree(ROOT / "sizes", tmp_path / "sizes")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    aws_log = tmp_path / "aws.log"
    aws = bin_dir / "aws"
    aws.write_text(
        """#!/bin/bash
printf '%s\\n' "$*" >> "$AWS_LOG"
case "$*" in
  *describe-instance-types*) printf 'arm64\\n' ;;
  *describe-images*) printf 'ami-test\\n' ;;
  *run-instances*) printf '{"Instances":[{"InstanceId":"i-test","PrivateIpAddress":"10.0.0.1"}]}\\n' ;;
esac
"""
    )
    aws.chmod(0o755)

    env = os.environ.copy()
    env.pop("timeout", None)
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "AWS_LOG": str(aws_log),
            "machine": "m7g.xlarge",
            "size": "S",
            "systems": "clickhouse",
        }
    )
    subprocess.run(
        ["bash", "run-benchmark.sh"],
        cwd=tmp_path,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    rendered = (tmp_path / "cloud-init.sh").read_text()
    assert "@bootstrap_deps@" not in rendered
    assert "bench_install_cloud_deps()" in rendered
    assert "bench_verify_cloud_deps()" in rendered
    assert "deps install starting" in rendered
    assert "deps install FAILED after retries" in rendered
    assert "deps verify FAILED" in rendered
    assert "shutdown now" in rendered
    assert "timeout \"$apt_timeout\" apt-get update -y" in rendered
    assert "python3-snappy" in rendered
    assert "swap ready" in rendered