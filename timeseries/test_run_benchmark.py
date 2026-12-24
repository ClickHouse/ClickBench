import base64
import gzip
import json
import os
import pathlib
import shutil
import subprocess


ROOT = pathlib.Path(__file__).parent


def test_optional_network_and_ssh_settings(tmp_path):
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
            "systems": "victoriametrics-single",
            "subnet": "subnet-test",
            "sg": "sg-test",
            "ssh_pubkey": "ssh-ed25519 AAAATEST benchmark",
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

    launch = aws_log.read_text().splitlines()[-1]
    assert "--subnet-id subnet-test" in launch
    assert "--security-group-ids sg-test" in launch
    assert "Value=timeseries-S-victoriametrics-single" in launch

    rendered = (tmp_path / "cloud-init.sh").read_text()
    assert "@ssh_pubkey_b64@" not in rendered
    assert "c3NoLWVkMjU1MTkgQUFBQVRFU1QgYmVuY2htYXJr" in rendered
    assert "timeout 172800 ./run.sh" in rendered or "timeout 172800" in rendered


def _run_benchmark(tmp_path, extra_env):
    shutil.copy(ROOT / "run-benchmark.sh", tmp_path)
    shutil.copy(ROOT / "cloud-init.sh.in", tmp_path)
    if not (tmp_path / "lib").exists():
        shutil.copytree(ROOT / "lib", tmp_path / "lib")
    if not (tmp_path / "sizes").exists():
        shutil.copytree(ROOT / "sizes", tmp_path / "sizes")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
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
            "machine": "m7g.4xlarge",
            "size": "L",
            "subnet": "subnet-test",
            "sg": "sg-test",
        }
    )
    env.update(extra_env)
    subprocess.run(
        ["bash", "run-benchmark.sh"],
        cwd=tmp_path,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    return (tmp_path / "cloud-init.sh").read_text()


def test_es_uses_size_timeout(tmp_path):
    rendered = _run_benchmark(tmp_path, {"systems": "elasticsearch", "size": "L", "machine": "m7g.4xlarge"})
    assert "timeout 604800" in rendered


def test_non_es_keeps_48h_timeout(tmp_path):
    rendered = _run_benchmark(tmp_path, {"systems": "prometheus", "size": "L", "machine": "m7g.4xlarge"})
    assert "timeout 172800" in rendered
    assert "timeout 604800" not in rendered


def test_keep_preserves_adapter_data(tmp_path):
    rendered = _run_benchmark(
        tmp_path,
        {
            "systems": "prometheus",
            "size": "L",
            "machine": "m7g.4xlarge",
            "keep": "1",
        },
    )
    assert "keep='1'" in rendered
    assert '[ "$keep" = "1" ] && export BENCH_KEEP=1' in rendered
    assert "export BENCH_DATA_PARENT=/mnt/timeseries" in rendered
    assert "bench_mount_data_volume" in rendered

    launch = (tmp_path / "aws.log").read_text().splitlines()[-1]
    assert "--instance-initiated-shutdown-behavior stop" in launch
    assert '"DeleteOnTermination":false' in launch or '"DeleteOnTermination": false' in launch
    assert '"DeviceName":"/dev/sda1"' in launch or '"DeviceName": "/dev/sda1"' in launch
    assert '"DeviceName":"/dev/sdf"' in launch or '"DeviceName": "/dev/sdf"' in launch
    assert '"VolumeSize":100' in launch or '"VolumeSize": 100' in launch
    # L size profile data disk is 1536 GiB
    assert '"VolumeSize":1536' in launch or '"VolumeSize": 1536' in launch


def test_default_launch_uses_two_volumes_and_terminate(tmp_path):
    _run_benchmark(
        tmp_path,
        {
            "systems": "prometheus",
            "size": "S",
            "machine": "m7g.xlarge",
        },
    )
    launch = (tmp_path / "aws.log").read_text().splitlines()[-1]
    assert "--instance-initiated-shutdown-behavior terminate" in launch
    assert '"DeviceName":"/dev/sda1"' in launch or '"DeviceName": "/dev/sda1"' in launch
    assert '"DeviceName":"/dev/sdf"' in launch or '"DeviceName": "/dev/sdf"' in launch
    assert '"VolumeSize":100' in launch or '"VolumeSize": 100' in launch
    # Root is 100; S data disk is also 100. Both must appear.
    assert launch.count('"VolumeSize":100') + launch.count('"VolumeSize": 100') >= 2
    assert '"DeleteOnTermination":true' in launch or '"DeleteOnTermination": true' in launch
    assert '"DeleteOnTermination":false' not in launch and '"DeleteOnTermination": false' not in launch


def test_adapter_versions_exported(tmp_path):
    rendered = _run_benchmark(
        tmp_path,
        {
            "systems": "prometheus",
            "size": "L",
            "machine": "m7g.4xlarge",
            "adapter_versions": "BENCH_PROM_VERSION=3.14.0",
        },
    )
    assert "adapter_versions='BENCH_PROM_VERSION=3.14.0'" in rendered
    assert "Adapter versions: $adapter_versions" in rendered
    assert 'export "$_tok"' in rendered


def test_clickhouse_launch_downloads_master(tmp_path):
    rendered = _run_benchmark(
        tmp_path,
        {
            "systems": "clickhouse",
            "size": "S",
            "machine": "m7g.xlarge",
        },
    )
    assert "https://builds.clickhouse.com/master/aarch64/clickhouse" in rendered
    assert "https://builds.clickhouse.com/master/amd64/clickhouse" in rendered
    assert 'fetch_url="${download_url}?t=$(date +%s)"' in rendered
    assert "curl -fSL -o .bin/clickhouse" in rendered
    assert "curl https://clickhouse.com/ | sh" not in rendered


def test_user_data_is_gzipped_under_the_ec2_limit(tmp_path):
    # size=L with no systems filter renders the full default league, the
    # largest cloud-init.sh this repository produces today.
    rendered = _run_benchmark(tmp_path, {"systems": "", "size": "L", "machine": "m7g.4xlarge"})

    launch = (tmp_path / "aws.log").read_text().splitlines()[-1]
    assert "--user-data fileb://cloud-init.sh.gz" in launch
    assert "--user-data file://cloud-init.sh " not in launch

    gz_path = tmp_path / "cloud-init.sh.gz"
    assert gz_path.exists()
    assert gzip.decompress(gz_path.read_bytes()).decode() == rendered

    b64_bytes = len(base64.b64encode(gz_path.read_bytes()))
    assert b64_bytes <= 16384, f"user-data would be {b64_bytes} base64 bytes; EC2 limit is 16384"


def _report_failure(rendered, tmp_path):
    """Run report_failure of the rendered cloud-init and return what it sends."""
    start = rendered.index("report_failure() {")
    function = rendered[start:rendered.index("\n}\n", start) + 3]
    return subprocess.run(
        ["bash", "-c", f'curl() {{ cat; }}\nRESULTS_URL=x\n{function}\nreport_failure 124'],
        check=True, capture_output=True, text=True,
    ).stdout


def test_pull_request_run_is_tagged_and_reports_failure(tmp_path):
    rendered = _run_benchmark(tmp_path, {"systems": "prometheus", "clickbench_pr": "4500"})
    assert "--arg pr '4500'" in rendered
    sent = json.loads(_report_failure(rendered, tmp_path))
    assert len(sent.pop("run_id")) == 36
    assert sent == {
        "kind": "timeseries-benchmark-failure", "clickbench_pr": "4500", "systems": "prometheus",
        "size": "L", "machine": "m7g.4xlarge", "exit_status": "124",
    }


def test_other_run_has_no_pull_request(tmp_path):
    rendered = _run_benchmark(tmp_path, {"systems": "prometheus"})
    assert "--arg pr ''" in rendered
    assert _report_failure(rendered, tmp_path) == ""
