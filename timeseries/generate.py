#!/usr/bin/env python3
"""Deterministic Kubernetes time-series dataset generator.

Default path writes manifest-only (stream mode): adapters generate
remote-write frames during load via ``lib.stream_gen``. Optional
``--write-frames`` / ``--write-jsonl`` materialize on-disk artifacts for
small smoke datasets only; do not use for 30d / ~1B sample windows.
"""

import argparse
import gzip
import hashlib
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from lib import prom_io, stream_gen


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--nodes", type=int, default=10)
    ap.add_argument("--namespaces", type=int, default=20)
    ap.add_argument("--pods-per-ns", type=int, default=10)
    ap.add_argument("--containers-per-pod", type=int, default=2)
    ap.add_argument("--cpus-per-node", type=int, default=4)
    ap.add_argument("--workloads-per-ns", type=int, default=0)
    ap.add_argument(
        "--scale",
        default=1,
        help="size profile name (S/M/L/XL/XXL) or integer multiplier (default 1)",
    )
    ap.add_argument("--seed", type=int, default=1729)
    ap.add_argument("--start", type=int, default=1704067200)
    ap.add_argument("--step", type=int, default=15)
    ap.add_argument("--num-steps", type=int, default=240)
    ap.add_argument(
        "--days",
        type=float,
        default=0.0,
        help="window length in days; when > 0, sets num-steps = round(days*86400/step)",
    )
    ap.add_argument("--frame-steps", type=int, default=30)
    ap.add_argument(
        "--out-dir",
        default=os.path.join(os.path.dirname(os.path.realpath(__file__)), "dataset"),
    )
    ap.add_argument(
        "--write-frames",
        action="store_true",
        help="also write timeseries.remote_write.pb.snappy (small windows only)",
    )
    ap.add_argument(
        "--write-jsonl",
        action="store_true",
        help="also write timeseries.jsonl.gz (small windows only; materializes all samples)",
    )
    ap.add_argument(
        "--manifest-only",
        action="store_true",
        default=False,
        help="explicit stream-mode flag (default when neither --write-frames nor --write-jsonl)",
    )
    args = ap.parse_args()

    from lib.scale_size import parse_scale

    scale_size, scale_int = parse_scale(args.scale)
    args.scale_size = scale_size
    args.scale = scale_int

    model, specs, meta = stream_gen.build_corpus(args)
    os.makedirs(args.out_dir, exist_ok=True)

    write_disk = args.write_frames or args.write_jsonl
    if write_disk and meta["total_samples"] > 50_000_000:
        print(
            f"ERROR: refusing on-disk materialization of {meta['total_samples']:,} samples; "
            "use stream-during-load (omit --write-frames/--write-jsonl)",
            file=sys.stderr,
        )
        sys.exit(2)

    artifacts = None
    pb_path = os.path.join(args.out_dir, "timeseries.remote_write.pb.snappy")
    jsonl_path = os.path.join(args.out_dir, "timeseries.jsonl.gz")

    if args.write_jsonl:
        # Materialize full series for JSONL (smoke only).
        wobble, span = stream_gen.ts_jitter_bounds(args.step)
        with gzip.GzipFile(jsonl_path, "wb", mtime=0) as gz:
            for labels, kind, params, jit in specs:
                offset = (jit % span) if model.ts_jitter else 0
                samples = [
                    (
                        int((args.start + i * args.step) * 1000)
                        + (
                            offset
                            + stream_gen.splitmix64((jit + i) & stream_gen._M64) % wobble
                            if model.ts_jitter
                            else 0
                        ),
                        stream_gen._value_at(model, kind, params, i, args.step),
                    )
                    for i in range(meta["num_steps"])
                ]
                line = json.dumps(
                    {
                        "metric": dict(sorted(labels.items())),
                        "samples": [[ts, v] for ts, v in samples],
                    },
                    separators=(",", ":"),
                    sort_keys=True,
                )
                gz.write((line + "\n").encode("utf-8"))
        jsonl_sha = _sha256_file(jsonl_path)
        with open(jsonl_path + ".sha256", "w") as f:
            f.write(f"{jsonl_sha}  {os.path.basename(jsonl_path)}\n")
        artifacts = artifacts or {}
        artifacts["jsonl_gz"] = {
            "path": os.path.basename(jsonl_path),
            "sha256": jsonl_sha,
        }

    if args.write_frames:
        num_frames = 0
        with open(pb_path, "wb") as out:
            for body in stream_gen.iter_frames(
                model,
                specs,
                args.start,
                args.step,
                meta["num_steps"],
                args.frame_steps,
            ):
                out.write(struct.pack(">I", len(body)))
                out.write(body)
                num_frames += 1
        meta["num_frames"] = num_frames
        pb_sha = _sha256_file(pb_path)
        with open(pb_path + ".sha256", "w") as f:
            f.write(f"{pb_sha}  {os.path.basename(pb_path)}\n")
        artifacts = artifacts or {}
        artifacts["remote_write_pb_snappy"] = {
            "path": os.path.basename(pb_path),
            "sha256": pb_sha,
        }
        meta["mode"] = "file"
    else:
        meta["mode"] = "stream"

    stream_gen.write_manifest(args.out_dir, meta, artifacts=artifacts)

    print(
        f"generated: mode={meta['mode']} series={meta['series_count']} "
        f"samples={meta['total_samples']} frames={meta['num_frames']} "
        f"nodes={meta['topology']['nodes']} ns={meta['topology']['namespaces']} "
        f"pods={meta['topology']['pods']} "
        f"window=[{meta['start_unix']}, {meta['end_unix']}] step={meta['step_seconds']}s",
        file=sys.stderr,
    )
    print(f"  {os.path.join(args.out_dir, 'manifest.json')}", file=sys.stderr)
    if args.write_frames:
        print(f"  {pb_path}", file=sys.stderr)
    if args.write_jsonl:
        print(f"  {jsonl_path}", file=sys.stderr)


if __name__ == "__main__":
    main()
