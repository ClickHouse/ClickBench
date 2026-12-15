#!/usr/bin/env python3
"""Reference-side frame emitter for the loadgen identity gate.

Rebuilds the dataset from a dataset manifest (same path the Go loader uses) and
writes selected remote-write frames to a file in the framed format
(4-byte big-endian length + snappy WriteRequest body per frame). The Go
loader's --frames-out flag produces the same format; tools/frames_hash.py
compares the two.
"""

import argparse
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
from lib import stream_gen


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dataset-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument(
        "--frames",
        default="",
        help="comma-separated frame indices to emit (default: all)",
    )
    ap.add_argument("--time-shift-ms", type=int, default=0)
    args = ap.parse_args()

    manifest_path = os.path.join(args.dataset_dir, "manifest.json")
    model, specs, meta = stream_gen.corpus_from_manifest(manifest_path)
    start = meta["start_unix"]
    step = meta["step_seconds"]
    num_steps = meta["num_steps"]
    frame_steps = meta["frame_steps"]

    ranges = [
        (a, min(a + frame_steps, num_steps))
        for a in range(0, num_steps, frame_steps)
    ]
    if args.frames.strip():
        indices = sorted(int(p) for p in args.frames.split(",") if p.strip())
        for idx in indices:
            if idx < 0 or idx >= len(ranges):
                raise SystemExit(f"frame index {idx} out of range [0, {len(ranges)})")
        selected = [ranges[i] for i in indices]
    else:
        selected = ranges

    with open(args.out, "wb") as out:
        for a, b in selected:
            body = stream_gen.build_one_frame(
                model, specs, start, step, a, b, args.time_shift_ms
            )
            out.write(struct.pack(">I", len(body)))
            out.write(body)
    print(
        f"wrote {len(selected)} frame(s) to {args.out} "
        f"(series={len(specs)}, shift={args.time_shift_ms}ms)",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
