#!/usr/bin/env python3
"""Host hardware helpers.

Run: python3 -m lib.test_host_hardware
"""

from __future__ import annotations

import json
import os
import sys
import tempfile

from lib.host_hardware import (
    HISTORIC_IOPS,
    HISTORIC_THROUGHPUT_MIBPS,
    HISTORIC_VOLUME_GIB,
    attach_host,
    backfill_file,
    from_env,
    historic_host,
    instance_type_from_machine,
    looks_like_ec2_machine,
)


def test_machine_labels():
    assert looks_like_ec2_machine("c6a-4xlarge")
    assert looks_like_ec2_machine("m7g-xlarge")
    assert looks_like_ec2_machine("m7g-16xlarge")
    assert looks_like_ec2_machine("r6a-4xlarge-days2")
    assert instance_type_from_machine("c6a-4xlarge") == "c6a.4xlarge"
    assert instance_type_from_machine("m7g-xlarge") == "m7g.xlarge"
    assert instance_type_from_machine("r6a-4xlarge-days2") == "r6a.4xlarge"


def test_historic_host():
    host = historic_host("c6a-4xlarge")
    assert host == {
        "instance_type": "c6a.4xlarge",
        "volume_gib": HISTORIC_VOLUME_GIB,
        "iops": HISTORIC_IOPS,
        "throughput_mibps": HISTORIC_THROUGHPUT_MIBPS,
    }


def test_from_env_size_config():
    old = os.environ.get("BENCH_SIZE")
    for key in (
        "BENCH_SIZE",
        "BENCH_SCALE",
        "BENCH_EC2_TYPE",
        "BENCH_EC2_DISK_GB",
        "BENCH_EBS_IOPS",
        "BENCH_EBS_THROUGHPUT",
    ):
        os.environ.pop(key, None)
    try:
        host = from_env("L")
        assert host["instance_type"] == "m7g.4xlarge"
        assert host["volume_gib"] == 1536
        assert host["iops"] == 40000
        assert host["throughput_mibps"] == 1250
        os.environ["BENCH_EC2_TYPE"] = "m7g.4xlarge"
        os.environ["BENCH_EC2_DISK_GB"] = "2000"
        os.environ["BENCH_EBS_IOPS"] = "40000"
        os.environ["BENCH_EBS_THROUGHPUT"] = "1250"
        host = from_env("L")
        assert host["volume_gib"] == 2000
    finally:
        for key in (
            "BENCH_SIZE",
            "BENCH_SCALE",
            "BENCH_EC2_TYPE",
            "BENCH_EC2_DISK_GB",
            "BENCH_EBS_IOPS",
            "BENCH_EBS_THROUGHPUT",
        ):
            os.environ.pop(key, None)
        if old is not None:
            os.environ["BENCH_SIZE"] = old


def test_attach_and_backfill():
    single = {"backend": "prometheus", "machine": "c6a-4xlarge", "scale_size": "L"}
    assert attach_host(single)
    assert single["host"]["instance_type"] == "m7g.4xlarge"
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "c6a-4xlarge.json")
        with open(path, "w") as f:
            json.dump(
                {
                    "backend": "prometheus",
                    "machine": "c6a-4xlarge",
                    "scale_size": "L",
                    "queries": [{"name": "q"}],
                },
                f,
            )
        assert backfill_file(path, size="L")
        with open(path) as f:
            data = json.load(f)
        assert data["queries"] == [{"name": "q"}]
        assert data["host"]["instance_type"] == "c6a.4xlarge"
        assert data["host"]["iops"] == HISTORIC_IOPS


def main():
    test_machine_labels()
    test_historic_host()
    test_from_env_size_config()
    test_attach_and_backfill()
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
