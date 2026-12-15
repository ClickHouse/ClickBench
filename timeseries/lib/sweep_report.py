#!/usr/bin/env python3
"""Aggregate a scale sweep into a latency-vs-cardinality report.

Reads results/sweep/scale-<S>/{clickhouse,prometheus,manifest}.json for every
scale produced by sweep.sh and renders results/sweep/sweep.md (+ prints it):

  - Overview per scale: series, samples, ingest throughput, storage bytes/sample,
    and the geomean query latency for each backend plus the geomean CH/Prom
    latency ratio (the headline "does the gap narrow with cardinality?" number).
  - CH/Prom latency ratio per query across scales.
  - ClickHouse absolute latency (ms) per query across scales.

Latency per query is the min of the recorded runs,
matching compare.py.
"""

import argparse
import glob
import json
import math
import os
import re


def load(path):
    with open(path) as f:
        return json.load(f)


def min_latency_ms(q):
    ls = q.get("latencies") or []
    return (min(ls) * 1000.0) if ls else None


def geomean(values):
    vals = [v for v in values if v is not None and v > 0]
    if not vals:
        return None
    return math.exp(sum(math.log(v) for v in vals) / len(vals))


def fmt(x, nd=2):
    return "n/a" if x is None else f"{x:.{nd}f}"


def fmt_int(n):
    return "n/a" if n is None else f"{int(n):,}"


def discover_points(sweep_dir, axis):
    """Discover <axis>-<value> dirs (axis in {scale, days}); sort by numeric value.

    Returns list of (value_float, value_str, dir). value_str preserves the dir
    suffix so labels read naturally (e.g. days-1.5 -> "1.5").
    """
    points = []
    for d in glob.glob(os.path.join(sweep_dir, f"{axis}-*")):
        m = re.match(rf"{axis}-([0-9.]+)$", os.path.basename(d))
        if m and os.path.isfile(os.path.join(d, "clickhouse.json")):
            points.append((float(m.group(1)), m.group(1), d))
    points.sort(key=lambda t: t[0])
    return points


def bytes_per_sample(res):
    n = res.get("total_samples") or 0
    b = res.get("data_size_bytes") or 0
    return (b / n) if n else None


def build(sweep_dir, axis):
    points = discover_points(sweep_dir, axis)
    if not points:
        raise SystemExit(f"no {axis}-* dirs with results found under {sweep_dir}")

    cols = []  # one entry per sweep point
    query_order = []
    seen = set()
    for _val, val_str, d in points:
        ch = load(os.path.join(d, "clickhouse.json"))
        prom = load(os.path.join(d, "prometheus.json"))
        manifest = load(os.path.join(d, "manifest.json"))
        ch_q = {q["name"]: q for q in ch["queries"]}
        prom_q = {q["name"]: q for q in prom["queries"]}
        for q in ch["queries"]:
            if q["name"] not in seen:
                seen.add(q["name"])
                query_order.append(q["name"])
        ch_ms = {n: min_latency_ms(q) for n, q in ch_q.items()}
        pr_ms = {n: min_latency_ms(q) for n, q in prom_q.items()}
        ratios = []
        for n in ch_q:
            c, p = ch_ms.get(n), pr_ms.get(n)
            if c and p:
                ratios.append(c / p)
        cols.append({
            "point": val_str,
            "series": manifest.get("series_count"),
            "samples": manifest.get("total_samples"),
            "days": manifest.get("days"),
            "ch_load_sps": ch.get("samples_per_sec"),
            "pr_load_sps": prom.get("samples_per_sec"),
            "ch_bps": bytes_per_sample(ch),
            "pr_bps": bytes_per_sample(prom),
            "ch_ms": ch_ms,
            "pr_ms": pr_ms,
            "geo_ch": geomean(list(ch_ms.values())),
            "geo_pr": geomean(list(pr_ms.values())),
            "geo_ratio": geomean(ratios),
        })
    return cols, query_order


def render_md(cols, query_order, axis):
    is_days = axis == "days"
    prefix = "d" if is_days else "s"
    axis_col = "days" if is_days else "scale"
    pt_hdr = [f"{prefix}={c['point']}" for c in cols]
    out = []
    if is_days:
        out.append("# Days sweep: latency vs history depth (head→block reads)\n")
        out.append(f"- machine: `{os.environ.get('BENCH_MACHINE', '')}`")
        out.append(f"- days: {', '.join(c['point'] for c in cols)} "
                   f"(window length; samples-per-series grows at fixed cardinality)")
        out.append(f"- fixed cardinality: {fmt_int(cols[0]['series'])} series; "
                   "a multi-day window spans many Prometheus 2h block ranges so the "
                   "head compacts to on-disk blocks (queries read from blocks)")
    else:
        out.append("# Scale sweep: latency vs cardinality\n")
        out.append(f"- machine: `{os.environ.get('BENCH_MACHINE', '')}`")
        out.append(f"- scales: {', '.join(c['point'] for c in cols)} "
                   f"(`--scale` multiplies pods-per-namespace)")
    out.append("- latency = min of recorded runs, ms; ratio = ClickHouse / Prometheus\n")

    out.append(f"## Overview per {axis_col}\n")
    out.append(f"| {axis_col} | series | samples | CH load (s/s) | Prom load (s/s) | "
               "CH B/sample | Prom B/sample | geomean CH ms | geomean Prom ms | geomean CH/Prom |")
    out.append("|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|")
    for c in cols:
        out.append(
            f"| {c['point']} | {fmt_int(c['series'])} | {fmt_int(c['samples'])} | "
            f"{fmt_int(c['ch_load_sps'])} | {fmt_int(c['pr_load_sps'])} | "
            f"{fmt(c['ch_bps'])} | {fmt(c['pr_bps'])} | "
            f"{fmt(c['geo_ch'])} | {fmt(c['geo_pr'])} | {fmt(c['geo_ratio'])}x |"
        )
    out.append("")
    if is_days:
        out.append("> The geomean CH/Prom column is the headline: as the window grows, "
                   "Prometheus must serve more of each query from compacted on-disk blocks "
                   "instead of its in-memory head. If the ratio falls, ClickHouse's columnar "
                   "on-disk storage is closing the gap as the read shifts off Prometheus's "
                   "head; the `t5_wide_range_*` full-window scans are the most block-bound.\n")
    else:
        out.append("> The geomean CH/Prom column is the headline: if it falls as "
                   "scale grows, ClickHouse's per-query fixed overhead is amortizing and "
                   "the gap is closing; if it stays flat, Prometheus's in-memory head keeps "
                   "pace with the larger scan.\n")

    out.append("## CH/Prom latency ratio per query (×, lower = CH more competitive)\n")
    out.append("| query | " + " | ".join(pt_hdr) + " |")
    out.append("|---" + "|--:" * len(cols) + "|")
    for name in query_order:
        cells = []
        for c in cols:
            cm, pm = c["ch_ms"].get(name), c["pr_ms"].get(name)
            cells.append(f"{cm / pm:.1f}x" if (cm and pm) else "n/a")
        out.append(f"| `{name}` | " + " | ".join(cells) + " |")
    out.append("")

    out.append("## ClickHouse latency per query (ms)\n")
    out.append("| query | " + " | ".join(pt_hdr) + " |")
    out.append("|---" + "|--:" * len(cols) + "|")
    for name in query_order:
        cells = [fmt(c["ch_ms"].get(name)) for c in cols]
        out.append(f"| `{name}` | " + " | ".join(cells) + " |")
    out.append("")

    out.append("## Prometheus latency per query (ms)\n")
    out.append("| query | " + " | ".join(pt_hdr) + " |")
    out.append("|---" + "|--:" * len(cols) + "|")
    for name in query_order:
        cells = [fmt(c["pr_ms"].get(name)) for c in cols]
        out.append(f"| `{name}` | " + " | ".join(cells) + " |")
    out.append("")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sweep-dir", required=True)
    ap.add_argument("--axis", choices=("scale", "days"), default="scale")
    ap.add_argument("--machine", default=os.environ.get("BENCH_MACHINE"))
    ap.add_argument("--out")
    args = ap.parse_args()
    if args.machine:
        os.environ["BENCH_MACHINE"] = args.machine

    cols, query_order = build(args.sweep_dir, args.axis)
    md = render_md(cols, query_order, args.axis)
    out_path = args.out or os.path.join(args.sweep_dir, "sweep.md")
    with open(out_path, "w") as f:
        f.write(md)
    print(md)
    print(f"\nwrote {out_path}", flush=True)


if __name__ == "__main__":
    main()
