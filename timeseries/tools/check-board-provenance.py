#!/usr/bin/env python3
"""Reject a ClickHouse board result that a non-master binary produced.

The sink is world-writable and any run that does not set report=1 POSTs
under a board path, so a debug or pull-request run can reach
<system>/results/<size>/<date>/<machine>.json. A board entry measured off
master is not comparable to the rest of the board, and it breaks
tools/plan-comp-promql-benchmarks.py, which needs the range of commits
between the board hash and the current master binary.

A ClickHouse result is accepted only when both hold:

  1. its version string carries the official-build marker, and
  2. its git_hash is an ancestor of master in ClickHouse/ClickHouse.

Every other adapter is accepted: no other adapter takes a binary built
from a pull request.

The check fails closed. An unreadable file, an unparsable version, a
diverged hash and a GitHub API failure all reject, because none of them
prove the binary was master. The sink keeps its rows and the collector
runs hourly, so a row rejected on a transient API failure is checked again
on every run while it is within SINCE_HOURS.

    tools/check-board-provenance.py <result.json> [...]

Prints one tab-separated verdict per input path:

    KEEP<TAB><path><TAB>
    REJECT<TAB><path><TAB><reason>
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
from lib.board_provenance import (  # noqa: E402
    DEFAULT_CH_REPO,
    DEFAULT_MASTER_REF,
    check_result,
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--ch-repo", default=DEFAULT_CH_REPO)
    parser.add_argument("--master-ref", default=DEFAULT_MASTER_REF)
    parser.add_argument("results", nargs="*")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    root = os.path.abspath(args.root)
    for path in args.results:
        accepted, reason = check_result(
            path, root=root, ch_repo=args.ch_repo, master_ref=args.master_ref
        )
        decision = "KEEP" if accepted else "REJECT"
        print(f"{decision}\t{path}\t{reason}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
