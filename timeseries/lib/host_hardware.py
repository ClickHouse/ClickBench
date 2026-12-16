"""Host hardware recorded on single-host timeseries result JSON.

Size configs already carry instance_type, volume_gib, iops, and
throughput_mibps. This module copies them onto a result, or the env
overrides the launcher passed in.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys

from lib.scale_size import (
    load_size_config,
    machine_to_instance_type,
    resolve_size_env,
)

HISTORIC_VOLUME_GIB = 750
HISTORIC_IOPS = 12000
HISTORIC_THROUGHPUT_MIBPS = 1000

# c6a-4xlarge, m7g-xlarge, r6a-4xlarge-days2.
_EC2_MACHINE_RE = re.compile(
    r"^([a-z][a-z0-9]+)-(metal|xlarge|[0-9]+xlarge)(?:-.+)?$",
    re.IGNORECASE,
)


def looks_like_ec2_machine(machine: str | None) -> bool:
    if not machine:
        return False
    return bool(_EC2_MACHINE_RE.match(str(machine).strip()))


def instance_type_from_machine(machine: str) -> str | None:
    match = _EC2_MACHINE_RE.match(str(machine).strip())
    if not match:
        return None
    return machine_to_instance_type(f"{match.group(1)}-{match.group(2)}")


def historic_host(machine: str) -> dict | None:
    instance_type = instance_type_from_machine(machine)
    if not instance_type:
        return None
    return {
        "instance_type": instance_type,
        "volume_gib": HISTORIC_VOLUME_GIB,
        "iops": HISTORIC_IOPS,
        "throughput_mibps": HISTORIC_THROUGHPUT_MIBPS,
    }


def _int_env(*names):
    for name in names:
        raw = os.environ.get(name)
        if raw is None or str(raw).strip() == "":
            continue
        return int(raw)
    return None


def _resolve_size(size=None) -> str | None:
    if size is not None and str(size).strip():
        return str(size).strip().upper()
    try:
        letter, _n, _key = resolve_size_env()
    except ValueError:
        return None
    return letter


def from_env(size=None) -> dict | None:
    """Return a host object for a single-host size, else None."""
    letter = _resolve_size(size)
    cfg = None
    if letter:
        try:
            cfg = load_size_config(letter)
        except ValueError:
            cfg = None
    instance_type = os.environ.get("BENCH_EC2_TYPE") or (cfg or {}).get("instance_type")
    if instance_type:
        instance_type = str(instance_type).strip()
    volume = _int_env("BENCH_EC2_DISK_GB", "volume")
    iops = _int_env("BENCH_EBS_IOPS", "iops")
    throughput = _int_env("BENCH_EBS_THROUGHPUT", "throughput")
    if cfg is not None:
        if volume is None:
            volume = cfg.get("volume_gib")
        if iops is None:
            iops = cfg.get("iops")
        if throughput is None:
            throughput = cfg.get("throughput_mibps")
    if not instance_type:
        return None
    if volume is None or iops is None or throughput is None:
        return None
    return {
        "instance_type": instance_type,
        "volume_gib": int(volume),
        "iops": int(iops),
        "throughput_mibps": int(throughput),
    }


def host_for_result(res: dict) -> dict | None:
    size = res.get("scale_size") or res.get("size")
    host = from_env(size)
    if host:
        return host
    machine = res.get("machine")
    if looks_like_ec2_machine(machine):
        return from_env(size) or historic_host(machine)
    return None


def attach_host(res: dict) -> bool:
    """Set res['host'] for single-host results. Return True when changed."""
    host = host_for_result(res)
    if not host:
        return False
    if res.get("host") == host:
        return False
    res["host"] = host
    return True


def attach_file(path: str) -> bool:
    with open(path) as f:
        res = json.load(f)
    if not isinstance(res, dict):
        return False
    if not attach_host(res):
        return False
    with open(path, "w") as f:
        json.dump(res, f, indent=2, sort_keys=True)
        f.write("\n")
    return True


def backfill_file(path: str, size: str | None = None) -> bool:
    with open(path) as f:
        res = json.load(f)
    if not isinstance(res, dict):
        return False
    size = size or res.get("scale_size") or res.get("size")
    machine = res.get("machine") or os.path.splitext(os.path.basename(path))[0]
    host = historic_host(machine)
    if not host:
        return False
    if res.get("host") == host:
        return False
    res["host"] = host
    with open(path, "w") as f:
        json.dump(res, f, indent=2, sort_keys=True)
        f.write("\n")
    return True


def backfill_tree(root: str) -> list[str]:
    changed = []
    pattern = os.path.join(root, "*", "results", "*", "*", "*.json")
    for path in sorted(glob.glob(pattern)):
        if path.endswith("-diff.json"):
            continue
        size = os.path.basename(os.path.dirname(os.path.dirname(path)))
        if backfill_file(path, size=size):
            changed.append(os.path.relpath(path, root))
    return changed


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    attach = sub.add_parser("attach", help="add host to a just-written result JSON")
    attach.add_argument("path")
    dump = sub.add_parser("json", help="print host JSON for the current env/size")
    dump.add_argument("--size")
    backfill = sub.add_parser("backfill", help="stamp historic host onto result JSON files")
    backfill.add_argument("root")
    args = ap.parse_args(argv)
    if args.cmd == "json":
        json.dump(from_env(args.size), sys.stdout)
        sys.stdout.write("\n")
        return 0
    if args.cmd == "attach":
        attach_file(args.path)
        return 0
    changed = backfill_tree(args.root)
    for rel in changed:
        print(rel)
    print(f"{len(changed)} file(s)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
