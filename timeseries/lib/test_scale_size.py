#!/usr/bin/env python3
"""Size config loader.

Run: python3 -m lib.test_scale_size
"""

from __future__ import annotations

import json
import os
import sys
import tempfile

from lib.scale_size import (
    DISK_KEYS,
    RUN_MODE_SINGLE_HOST,
    instance_type_to_machine,
    load_all_configs,
    load_size_config,
    machine_to_instance_type,
    parse_scale,
    require_single_host,
    result_machine_matches,
)
def test_named_sizes_load():
    configs = load_all_configs()
    assert list(configs) == ["S", "M", "L", "XL", "XXL"]
    assert configs["S"]["instance_type"] == "m7g.xlarge"
    assert configs["S"]["machine"] == "m7g-xlarge"
    assert configs["M"]["instance_type"] == "m7g.2xlarge"
    assert configs["L"]["instance_type"] == "m7g.4xlarge"
    assert configs["XL"]["instance_type"] == "m7g.8xlarge"
    assert configs["XXL"]["run_mode"] == RUN_MODE_SINGLE_HOST
    assert configs["XXL"]["instance_type"] == "m7g.16xlarge"
    assert configs["XXL"]["machine"] == "m7g-16xlarge"
    assert configs["L"]["scale"] == 64
    assert configs["XL"]["step"] == 10
    assert configs["S"]["timeout_s"] == 172800
    assert configs["M"]["timeout_s"] == 604800
    assert configs["L"]["timeout_s"] == 604800
    assert configs["XL"]["timeout_s"] == 1036800
    assert configs["XXL"]["timeout_s"] == 1814400


def test_disk_profile_per_size():
    configs = load_all_configs()
    expected = {
        "S": (100, 40000, 1250),
        "M": (750, 40000, 1250),
        "L": (1536, 40000, 1250),
        "XL": (3072, 40000, 1250),
        "XXL": (6144, 80000, 2000),
    }
    for size, want in expected.items():
        got = tuple(configs[size][key] for key in DISK_KEYS)
        assert got == want, f"{size}: {got} != {want}"
def test_xxl_scale():
    assert parse_scale(256) == ("XXL", 256)
    assert parse_scale("XXL") == ("XXL", 256)


def test_machine_label_roundtrip():
    assert instance_type_to_machine("c6a.4xlarge") == "c6a-4xlarge"
    assert machine_to_instance_type("c6a-4xlarge") == "c6a.4xlarge"
    assert instance_type_to_machine("m6a.xlarge") == "m6a-xlarge"


def test_require_single_host():
    require_single_host("L")
    require_single_host("XXL")


def test_result_machine_matches():
    assert result_machine_matches("L", "m7g-4xlarge")
    assert not result_machine_matches("L", "c6a-4xlarge")
    assert result_machine_matches("XXL", "m7g-16xlarge")


def _write_sizes(tmp, overrides=None):
    """Write a valid sizes tree, then apply per-size key overrides."""
    overrides = overrides or {}
    configs = {
        "S": {"scale": 1, "step": 15, "instance_type": "m7g.xlarge"},
        "M": {"scale": 32, "step": 15, "instance_type": "m7g.2xlarge"},
        "L": {"scale": 64, "step": 15, "instance_type": "m7g.4xlarge"},
        "XL": {"scale": 128, "step": 10, "instance_type": "m7g.8xlarge"},
        "XXL": {"scale": 256, "step": 10, "instance_type": "m7g.16xlarge"},
    }
    for letter, cfg in configs.items():
        itype = cfg["instance_type"]
        body = {
            "size": letter,
            "scale": cfg["scale"],
            "step": cfg["step"],
            "days": 30,
            "run_mode": RUN_MODE_SINGLE_HOST,
            "instance_type": itype,
            "machine": instance_type_to_machine(itype),
            "volume_gib": 1536,
            "iops": 40000,
            "throughput_mibps": 1250,
            "timeout_s": 172800,
        }
        body.update(overrides.get(letter, {}))
        os.makedirs(os.path.join(tmp, letter), exist_ok=True)
        with open(os.path.join(tmp, letter, "config.json"), "w") as f:
            json.dump(body, f)
def _load_error(overrides):
    """Load a sizes tree built with ``overrides`` and return the error text."""
    with tempfile.TemporaryDirectory() as tmp:
        _write_sizes(tmp, overrides)
        load_all_configs.cache_clear()
        try:
            load_all_configs(tmp)
        except ValueError as e:
            return str(e)
        else:
            return ""
        finally:
            load_all_configs.cache_clear()
            load_size_config("L")


def test_invalid_config_rejected():
    err = _load_error({"L": {"run_mode": "manual"}})
    assert "run_mode must be single-host" in err, err


def test_missing_disk_keys_rejected():
    err = _load_error({"L": {"volume_gib": None}})
    assert "missing volume_gib for single-host" in err, err


def test_gp3_limits_rejected():
    err = _load_error({"L": {"iops": 80001}})
    assert "exceeds the gp3 limit 80000" in err, err
    err = _load_error({"L": {"throughput_mibps": 2001}})
    assert "exceeds the gp3 limit 2000" in err, err
    err = _load_error({"L": {"volume_gib": 64}})
    assert "exceeds 500 per provisioned GiB" in err, err
    err = _load_error({"L": {"iops": 4000}})
    assert "needs at least 5000 iops" in err, err


def test_cli_instance_type():
    from lib.scale_size import main_cli

    rc = main_cli(["instance-type", "--size", "XXL"])
    assert rc == 0
    rc = main_cli(["validate-machine", "--size", "L", "--machine", "m7g-4xlarge"])
    assert rc == 0
    rc = main_cli(["validate-machine", "--size", "M", "--machine", "c6a-4xlarge"])
    assert rc == 2


def test_missing_timeout_s_rejected():
    err = _load_error({"L": {"timeout_s": None}})
    assert "missing timeout_s for single-host" in err, err


def test_cli_timeout():
    import io
    from contextlib import redirect_stdout

    from lib.scale_size import main_cli

    out = io.StringIO()
    with redirect_stdout(out):
        rc = main_cli(["timeout", "--size", "S"])
    assert rc == 0
    assert out.getvalue().strip() == "172800"
    out = io.StringIO()
    with redirect_stdout(out):
        rc = main_cli(["timeout", "--size", "L"])
    assert rc == 0
    assert out.getvalue().strip() == "604800"


def test_cli_disk():
    import io
    from contextlib import redirect_stdout

    from lib.scale_size import main_cli

    out = io.StringIO()
    with redirect_stdout(out):
        rc = main_cli(["disk", "--size", "L"])
    assert rc == 0
    assert out.getvalue().strip().split("\t") == ["1536", "40000", "1250"]


def main():
    test_named_sizes_load()
    test_disk_profile_per_size()
    test_xxl_scale()
    test_machine_label_roundtrip()
    test_require_single_host()
    test_result_machine_matches()
    test_invalid_config_rejected()
    test_missing_disk_keys_rejected()
    test_gp3_limits_rejected()
    test_cli_instance_type()
    test_cli_disk()
    test_missing_timeout_s_rejected()
    test_cli_timeout()
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
