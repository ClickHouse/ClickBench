"""Named size profiles for the timeseries benchmark (S/M/L/XL/XXL).

Named sizes map to the pod-density multiplier historically called
``BENCH_SCALE``. A recorded size is a workload profile (scale + scrape
step) plus a machine and gp3 data-volume allocation from
``sizes/<size>/config.json``. Sweeps may still pass bare integers that
are not in the table.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
SIZES_DIR = os.path.join(REPO_ROOT, "sizes")
SIZE_ORDER = ("S", "M", "L", "XL", "XXL")
RUN_MODE_SINGLE_HOST = "single-host"
DEFAULT_STEP = 15
DISK_KEYS = ("volume_gib", "iops", "throughput_mibps")
# Per-volume gp3 ceilings and ratios, raised by AWS in September 2025.
GP3_MAX_IOPS = 80000
GP3_MAX_THROUGHPUT_MIBPS = 2000
GP3_MAX_IOPS_PER_GIB = 500
# The limit is 0.25 MiB/s of throughput per provisioned IOPS.
GP3_MAX_THROUGHPUT_IOPS_RATIO = 4


def instance_type_to_machine(instance_type: str) -> str:
    """EC2 type ``c6a.4xlarge`` to result label ``c6a-4xlarge``."""
    return str(instance_type).strip().replace(".", "-")


def machine_to_instance_type(machine: str) -> str:
    """Result label ``c6a-4xlarge`` to EC2 type ``c6a.4xlarge``."""
    label = str(machine).strip()
    if "." in label:
        return label
    return label.replace("-", ".", 1)


def _validate_gp3(cfg: dict, path: str) -> None:
    volume, iops, throughput = (cfg[key] for key in DISK_KEYS)
    if iops > GP3_MAX_IOPS:
        raise ValueError(f"{path}: iops {iops} exceeds the gp3 limit {GP3_MAX_IOPS}")
    if throughput > GP3_MAX_THROUGHPUT_MIBPS:
        raise ValueError(
            f"{path}: throughput_mibps {throughput} exceeds the gp3 limit "
            f"{GP3_MAX_THROUGHPUT_MIBPS}"
        )
    if iops > volume * GP3_MAX_IOPS_PER_GIB:
        raise ValueError(
            f"{path}: iops {iops} exceeds {GP3_MAX_IOPS_PER_GIB} per provisioned "
            f"GiB on a {volume} GiB volume"
        )
    if throughput * GP3_MAX_THROUGHPUT_IOPS_RATIO > iops:
        raise ValueError(
            f"{path}: throughput_mibps {throughput} needs at least "
            f"{throughput * GP3_MAX_THROUGHPUT_IOPS_RATIO} iops, got {iops}"
        )


def _validate_config(cfg: dict, path: str) -> dict:
    size = cfg.get("size")
    if size not in SIZE_ORDER:
        raise ValueError(f"{path}: size must be one of {', '.join(SIZE_ORDER)}")
    for key in ("scale", "step", "days"):
        if key not in cfg:
            raise ValueError(f"{path}: missing {key}")
        try:
            n = int(cfg[key]) if key != "days" else float(cfg[key])
        except (TypeError, ValueError) as e:
            raise ValueError(f"{path}: {key} must be a number") from e
        if n <= 0:
            raise ValueError(f"{path}: {key} must be > 0")
    cfg["scale"] = int(cfg["scale"])
    cfg["step"] = int(cfg["step"])
    cfg["days"] = float(cfg["days"])
    machine = cfg.get("machine")
    if not machine or not str(machine).strip():
        raise ValueError(f"{path}: machine is required")
    cfg["machine"] = str(machine).strip()
    run_mode = cfg.get("run_mode")
    if run_mode != RUN_MODE_SINGLE_HOST:
        raise ValueError(f"{path}: run_mode must be {RUN_MODE_SINGLE_HOST}")
    instance_type = cfg.get("instance_type")
    if not instance_type:
        raise ValueError(f"{path}: instance_type is required for {run_mode}")
    cfg["instance_type"] = str(instance_type).strip()
    expected = instance_type_to_machine(cfg["instance_type"])
    if cfg["machine"] != expected:
        raise ValueError(
            f"{path}: machine {cfg['machine']!r} does not match "
            f"instance_type {cfg['instance_type']!r} ({expected})"
        )
    for key in DISK_KEYS:
        if cfg.get(key) is None:
            raise ValueError(f"{path}: missing {key} for {run_mode}")
        try:
            cfg[key] = int(cfg[key])
        except (TypeError, ValueError) as e:
            raise ValueError(f"{path}: {key} must be an integer") from e
        if cfg[key] <= 0:
            raise ValueError(f"{path}: {key} must be > 0")
    _validate_gp3(cfg, path)
    timeout_s = cfg.get("timeout_s")
    if timeout_s is None:
        raise ValueError(f"{path}: missing timeout_s for {run_mode}")
    try:
        cfg["timeout_s"] = int(timeout_s)
    except (TypeError, ValueError) as e:
        raise ValueError(f"{path}: timeout_s must be an integer") from e
    if cfg["timeout_s"] <= 0:
        raise ValueError(f"{path}: timeout_s must be > 0")
    return cfg


@lru_cache(maxsize=1)
def load_all_configs(sizes_dir: str | None = None) -> dict[str, dict]:
    """Load and validate every ``sizes/<size>/config.json``."""
    root = sizes_dir or SIZES_DIR
    found = {}
    if not os.path.isdir(root):
        raise ValueError(f"missing sizes directory: {root}")
    for size in SIZE_ORDER:
        path = os.path.join(root, size, "config.json")
        if not os.path.isfile(path):
            raise ValueError(f"missing size config: {path}")
        with open(path) as f:
            cfg = json.load(f)
        if not isinstance(cfg, dict):
            raise ValueError(f"{path}: config must be an object")
        cfg = _validate_config(cfg, path)
        if cfg["size"] != size:
            raise ValueError(f"{path}: size {cfg['size']!r} does not match directory {size}")
        found[size] = cfg
    return found


def load_size_config(size: str, sizes_dir: str | None = None) -> dict:
    """Return the validated config for a named size."""
    name = str(size).strip().upper()
    configs = load_all_configs(sizes_dir)
    if name not in configs:
        known = ", ".join(SIZE_ORDER)
        raise ValueError(f"unknown size {size!r}: expected {known}")
    return dict(configs[name])


def _tables():
    configs = load_all_configs()
    sizes = {size: cfg["scale"] for size, cfg in configs.items()}
    profiles = {
        size: {"scale": cfg["scale"], "step": cfg["step"]}
        for size, cfg in configs.items()
    }
    int_to_size = {}
    for size, scale in sizes.items():
        int_to_size.setdefault(scale, size)
    return sizes, profiles, int_to_size


# Populated from sizes/*/config.json at import. Tests that need another
# sizes directory should call load_all_configs.cache_clear() after writing.
SIZES, PROFILES, INT_TO_SIZE = _tables()


def letter_for_scale(n: int) -> str | None:
    """Return the canonical size when ``n`` is an exact table value, else None."""
    try:
        n = int(n)
    except (TypeError, ValueError):
        return None
    return INT_TO_SIZE.get(n)


def default_step_for_size(scale_size: str | None) -> int:
    """Return the profile scrape step for a named size, else DEFAULT_STEP."""
    if not scale_size:
        return DEFAULT_STEP
    profile = PROFILES.get(str(scale_size).upper())
    if not profile:
        return DEFAULT_STEP
    return int(profile["step"])


def parse_scale(value) -> tuple[str | None, int]:
    """Parse a named or integer scale.

    Returns ``(scale_size, scale_int)``. Names are case-insensitive.
    Exact table integers resolve to their canonical name. Other integers return
    ``(None, n)``.
    """
    if value is None:
        raise ValueError("scale value is required")
    if isinstance(value, bool):
        raise ValueError(f"invalid scale: {value!r}")
    if isinstance(value, int):
        return letter_for_scale(value), value
    s = str(value).strip()
    if not s:
        raise ValueError("scale value is empty")
    upper = s.upper()
    if upper in SIZES:
        return upper, SIZES[upper]
    try:
        n = int(s)
    except ValueError as e:
        known = ", ".join(SIZES)
        raise ValueError(
            f"invalid scale {value!r}: expected name ({known}) or integer"
        ) from e
    if n < 1:
        raise ValueError(f"scale must be >= 1, got {n}")
    return letter_for_scale(n), n


def size_path_key(scale_size: str | None, scale_int: int) -> str:
    """Directory segment for results: name when known, else the integer."""
    if scale_size:
        return scale_size
    return str(int(scale_int))


def resolve_size_env(
    scale_value=None,
    size_value=None,
    default_scale: str = "L",
) -> tuple[str | None, int, str]:
    """Resolve ``(scale_size, scale_int, path_key)``.

    Prefer an explicit name from ``size_value`` / ``BENCH_SIZE`` when
    it matches the scale table; otherwise derive from ``scale_value`` /
    ``BENCH_SCALE`` (default ``L``).
    """
    if size_value is None:
        size_value = os.environ.get("BENCH_SIZE")
    # Do not substitute default_scale here: an explicit size name must not
    # be forced to agree with an implicit L when BENCH_SCALE is unset.
    if scale_value is None:
        scale_value = os.environ.get("BENCH_SCALE")

    if size_value is not None and str(size_value).strip():
        size_letter, size_int = parse_scale(size_value)
        if size_letter is None:
            raise ValueError(
                f"BENCH_SIZE/size must be a named size, got {size_value!r}"
            )
        if scale_value is not None and str(scale_value).strip():
            _scale_letter, scale_int = parse_scale(scale_value)
            if scale_int != size_int:
                raise ValueError(
                    f"BENCH_SIZE={size_letter} ({size_int}) disagrees with "
                    f"BENCH_SCALE={scale_value!r} ({scale_int})"
                )
            return size_letter, size_int, size_path_key(size_letter, size_int)
        return size_letter, size_int, size_path_key(size_letter, size_int)

    letter, n = parse_scale(scale_value if scale_value is not None else default_scale)
    return letter, n, size_path_key(letter, n)


def require_single_host(size: str) -> dict:
    """Return the size config for a single-host run."""
    return load_size_config(size)


def result_machine_matches(size: str, machine: str) -> bool:
    """True when ``machine`` is the recorded label for ``size``."""
    cfg = load_size_config(size)
    return str(machine).strip() == cfg["machine"]


def main_cli(argv=None) -> int:
    """CLI for shell helpers.

    ``parse <value>`` prints ``letter_or_empty\\tint\\tpath_key``.
    ``resolve [--scale V] [--size V]`` same, from args/env.
    ``step [--size V] [--scale V]`` prints the default scrape step.
    ``instance-type [--size V]`` prints the EC2 type.
    ``disk [--size V]`` prints ``volume_gib\\tiops\\tthroughput_mibps``.
    ``timeout [--size V]`` prints ``timeout_s``.
    ``machine [--size V]`` prints the result machine label.
    ``run-mode [--size V]`` prints single-host.
    ``validate-machine --size V --machine LABEL`` exits 0 when the label matches.
    """
    import sys

    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(
            "usage: python3 -m lib.scale_size parse <value>\n"
            "       python3 -m lib.scale_size resolve [--scale V] [--size V]\n"
            "       python3 -m lib.scale_size step [--scale V] [--size V]\n"
            "       python3 -m lib.scale_size instance-type [--size V]\n"
            "       python3 -m lib.scale_size disk [--size V]\n"
            "       python3 -m lib.scale_size timeout [--size V]\n"
            "       python3 -m lib.scale_size machine [--size V]\n"
            "       python3 -m lib.scale_size run-mode [--size V]\n"
            "       python3 -m lib.scale_size validate-machine --size V --machine LABEL",
            file=sys.stderr,
        )
        return 2
    cmd = args[0]
    try:
        if cmd == "parse" and len(args) == 2:
            letter, n = parse_scale(args[1])
            print(f"{letter or ''}\t{n}\t{size_path_key(letter, n)}")
            return 0
        if cmd == "validate-machine":
            size_v = None
            machine_v = None
            i = 1
            while i < len(args):
                if args[i] == "--size" and i + 1 < len(args):
                    size_v = args[i + 1]
                    i += 2
                    continue
                if args[i] == "--machine" and i + 1 < len(args):
                    machine_v = args[i + 1]
                    i += 2
                    continue
                print(f"unknown arg: {args[i]}", file=sys.stderr)
                return 2
            if not size_v or not machine_v:
                print("ERROR: validate-machine requires --size and --machine", file=sys.stderr)
                return 2
            letter, _n, _key = resolve_size_env(size_value=size_v)
            if not letter:
                raise ValueError(f"no named size for {size_v!r}")
            if not result_machine_matches(letter, machine_v):
                cfg = load_size_config(letter)
                print(
                    f"ERROR: machine {machine_v!r} does not match size {letter} "
                    f"({cfg['machine']})",
                    file=sys.stderr,
                )
                return 2
            print("ok")
            return 0
        if cmd in (
            "resolve",
            "step",
            "instance-type",
            "disk",
            "timeout",
            "machine",
            "run-mode",
        ):
            scale_v = None
            size_v = None
            i = 1
            while i < len(args):
                if args[i] == "--scale" and i + 1 < len(args):
                    scale_v = args[i + 1]
                    i += 2
                    continue
                if args[i] == "--size" and i + 1 < len(args):
                    size_v = args[i + 1]
                    i += 2
                    continue
                print(f"unknown arg: {args[i]}", file=sys.stderr)
                return 2
            letter, n, key = resolve_size_env(scale_value=scale_v, size_value=size_v)
            if cmd == "step":
                print(default_step_for_size(letter))
                return 0
            if cmd == "resolve":
                print(f"{letter or ''}\t{n}\t{key}")
                return 0
            if not letter:
                raise ValueError(f"no named size for scale {n}")
            cfg = load_size_config(letter)
            if cmd == "run-mode":
                print(cfg["run_mode"])
                return 0
            if cmd == "machine":
                print(cfg["machine"])
                return 0
            cfg = require_single_host(letter)
            if cmd == "disk":
                print("\t".join(str(cfg[key]) for key in DISK_KEYS))
                return 0
            if cmd == "timeout":
                if cfg.get("timeout_s") is None:
                    print(
                        f"ERROR: size {cfg.get('size')!r} has no timeout_s",
                        file=sys.stderr,
                    )
                    return 2
                print(cfg["timeout_s"])
                return 0
            print(cfg["instance_type"])
            return 0
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    print("usage: python3 -m lib.scale_size parse|resolve|step|instance-type|disk|timeout|machine|run-mode|validate-machine ...", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main_cli())
