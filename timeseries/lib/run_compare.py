#!/usr/bin/env python3
"""Build the JSON payload used by the run-comparison results view."""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
from lib.run_diff import comparison_payload, load


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--previous", required=True, help="previous result JSON")
    ap.add_argument("--current", required=True, help="current result JSON")
    ap.add_argument("--system", required=True)
    ap.add_argument("--machine", required=True)
    ap.add_argument("--output", required=True)
    args = ap.parse_args()

    payload = comparison_payload(
        args.system,
        args.machine,
        load(args.previous),
        load(args.current),
    )
    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    with open(args.output, "w") as output:
        json.dump(payload, output, indent=2, sort_keys=True)
        output.write("\n")


if __name__ == "__main__":
    main()
