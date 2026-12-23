#!/usr/bin/env python3
"""Raise adapter pins in benchmark.sh to the versions a result measured.

The version scheduler dispatches max(pin, latest release), so a scheduled
run can measure a release newer than the pin. Without this step the pin
keeps its old value and a manual ./run.sh no longer matches the board.

Reads <system>/results/<size>/<date>/<machine>.json paths, takes the
version each one recorded, and rewrites the matching ${BENCH_*_VERSION:-}
default. A pin only moves up, so an older backfilled result cannot lower
it and a second run over the same files changes nothing.

    tools/bump-adapter-pins.py <result.json> [...]

Prints one changed pin file per line on stdout.
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
from lib.adapter_versions import (  # noqa: E402
    ADAPTERS,
    bump_pin_text,
    load_result,
    parse_ingest_prometheus,
    pin_path,
    result_is_complete,
    strip_result_prefix,
)


def adapter_of(path: str) -> str | None:
    parts = path.replace(os.sep, "/").split("/")
    if len(parts) < 5 or parts[-4] != "results":
        return None
    adapter = parts[-5]
    return adapter if adapter in ADAPTERS else None


def measured_versions(adapter: str, data: dict) -> dict[str, str]:
    """The version each knob of this adapter actually ran at."""
    out: dict[str, str] = {}
    for knob in ADAPTERS[adapter]["knobs"]:
        if knob.get("role") == "ingest":
            found = parse_ingest_prometheus(data)
        else:
            found = strip_result_prefix(data.get("version"), knob.get("result_prefix") or "")
        if found:
            out[knob["env"]] = found
    return out


def bump_from_results(
    root: str, paths: list[str], *, dry_run: bool = False
) -> dict[str, list[tuple[str, str, str]]]:
    """Apply every result to its pin file. Returns changes per pin file."""
    changes: dict[str, list[tuple[str, str, str]]] = {}
    # thanos and thanos-query-frontend share thanos/benchmark.sh, so a file
    # is edited in memory and written once. Re-reading it per result would
    # report the same bump twice on a dry run.
    texts: dict[str, str] = {}
    original: dict[str, str] = {}

    for path in paths:
        adapter = adapter_of(path)
        if adapter is None:
            continue
        full = path if os.path.isabs(path) else os.path.join(root, path)
        data = load_result(full)
        # A failed or partial run must not advance the pin.
        if data is None or not result_is_complete(data, adapter):
            continue
        target = pin_path(root, adapter)
        if target not in texts:
            try:
                texts[target] = open(target).read()
            except OSError:
                continue
            original[target] = texts[target]
        for env, version in measured_versions(adapter, data).items():
            texts[target], old = bump_pin_text(texts[target], env, version)
            if old is not None:
                changes.setdefault(target, []).append((env, old, version))

    for target, text in texts.items():
        if text != original[target] and not dry_run:
            with open(target, "w") as handle:
                handle.write(text)
    return changes


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="report the pins that would move, but do not write them",
    )
    parser.add_argument("results", nargs="*")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    root = os.path.abspath(args.root)
    changes = bump_from_results(root, list(args.results), dry_run=args.dry_run)
    for target in sorted(changes):
        for env, old, new in changes[target]:
            print(f"{os.path.relpath(target, root)}\t{env}\t{old}\t{new}", file=sys.stderr)
        print(os.path.relpath(target, root))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
