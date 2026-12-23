#!/usr/bin/env python3
"""Target-vs-field per-query comparison generator.

Picks one system as the TARGET and compares its per-query latency against
every other discovered system, query by query, in two cache postures:
  - cold = first run after server start (no query-level result reuse)
  - warm = fastest of the runs
Slowdown = target / competitor (>1 means the target is slower), reported
per query for cold and warm (rows in suite execution order), plus geomean
summaries for cold and warm.

Result discovery is identical to lib/compare.py: the newest
<root>/<system>/results/<size>/<YYYYMMDD>/<machine>.json per system (or
--date to pin one). Prints a JSON comparison to stdout. Does not write
files.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
from lib.compare import (
    cold_latency,
    discover_results,
    fmt_int,
    geomean,
    warm_latency,
)
from lib.scale_size import resolve_size_env

# Fallback for result files that predate the horizon header field.
LEGACY_HORIZONS = ("1h", "24h", "7d", "30d")


def infer_horizon(q, name):
    h = (q or {}).get("horizon")
    if h:
        return h
    for cand in LEGACY_HORIZONS:
        if f"_{cand}_" in name or name.endswith(f"_{cand}"):
            return cand
    return None


def fmt_ms(ms):
    return "n/a" if ms is None else f"{ms:,.2f}"


def fmt_ratio(r):
    if r is None:
        return "n/a"
    # Two decimals when >= 1; three significant digits below so extreme
    # ratios (e.g. 0.0005x) do not collapse to 0.00x.
    return f"{r:,.2f}x" if r >= 1 else f"{r:.3g}x"


def query_order(target_data, others):
    """Target's query order first, then unseen queries from the field."""
    names = [q["name"] for q in target_data["queries"]]
    seen = set(names)
    for _, _, d in others:
        for q in d["queries"]:
            if q["name"] not in seen:
                names.append(q["name"])
                seen.add(q["name"])
    return names


def compare_pair(names, target_data, comp_data):
    """Per-query cold/warm rows plus overall / per-horizon geomean ratios."""
    tmap = {q["name"]: q for q in target_data["queries"]}
    cmap = {q["name"]: q for q in comp_data["queries"]}
    rows = []
    for name in names:
        tq, cq = tmap.get(name), cmap.get(name)
        t_ok = tq is not None and not tq.get("error")
        c_ok = cq is not None and not cq.get("error")
        row = {
            "query": name,
            "horizon": infer_horizon(tq or cq, name),
            "target_error": None if t_ok else (tq or {}).get("error", "missing"),
            "competitor_error": None
            if c_ok
            else (cq or {}).get("error", "missing"),
        }
        for kind, extract in (("cold", cold_latency), ("warm", warm_latency)):
            t_s = extract(tq) if t_ok else None
            c_s = extract(cq) if c_ok else None
            row[f"target_{kind}_ms"] = t_s * 1000 if t_s is not None else None
            row[f"competitor_{kind}_ms"] = c_s * 1000 if c_s is not None else None
            row[f"{kind}_slowdown"] = (t_s / c_s) if (t_s and c_s) else None
        rows.append(row)

    # Horizon buckets come from the data, in first-appearance order, the
    # same way lib/compare.py builds its per-horizon columns.
    horizons = []
    for r in rows:
        h = r["horizon"]
        if h and h not in horizons:
            horizons.append(h)

    def summarize(subset):
        cold = geomean([r["cold_slowdown"] for r in subset if r["cold_slowdown"]])
        warm = geomean([r["warm_slowdown"] for r in subset if r["warm_slowdown"]])
        return {
            "cold_slowdown": cold,
            "warm_slowdown": warm,
            "n_queries": sum(1 for r in subset if r["warm_slowdown"]),
        }

    # Rows stay in suite execution order (the target's query order).
    per_h = {h: summarize([r for r in rows if r["horizon"] == h]) for h in horizons}
    overall = summarize(rows)
    return {
        "queries": rows,
        "geomean_cold_slowdown": overall["cold_slowdown"],
        "geomean_warm_slowdown": overall["warm_slowdown"],
        "n_compared": overall["n_queries"],
        "horizons": horizons,
        "geomean_by_horizon": per_h,
    }


def build(target_name, results):
    by_backend = {b: (p, d) for b, p, d in results}
    if target_name not in by_backend:
        raise SystemExit(
            f"ERROR: target {target_name!r} not among discovered systems: "
            f"{', '.join(sorted(by_backend))}"
        )
    target_data = by_backend[target_name][1]
    others = [(b, p, d) for b, p, d in results if b != target_name]
    names = query_order(target_data, others)

    doc = {
        "target": target_name,
        "target_image": target_data.get("image")
        or target_data.get("version")
        or target_data.get("binary"),
        "target_date": target_data.get("date"),
        "machine": target_data.get("machine"),
        "size": target_data.get("scale_size") or target_data.get("size"),
        "scale": target_data.get("scale"),
        "days": target_data.get("days"),
        "total_samples": target_data.get("total_samples"),
        "competitors": [],
    }
    for b, _, d in others:
        pair = compare_pair(names, target_data, d)
        pair["competitor"] = b
        pair["competitor_image"] = d.get("image") or d.get("version") or d.get("binary")
        pair["competitor_date"] = d.get("date")
        doc["competitors"].append(pair)
    return doc


def render_pair_md(doc, pair):
    t = doc["target"]
    c = pair["competitor"]
    out = []
    out.append(f"# `{t}` vs `{c}`\n")
    out.append(
        f"| | system | version | run date | machine | size | scale | samples |\n"
        f"|---|---|---|---|---|---|--:|--:|\n"
        f"| target | `{t}` | {doc.get('target_image')} | {doc.get('target_date')} "
        f"| `{doc.get('machine')}` | {doc.get('size')} | {doc.get('scale')} "
        f"| {fmt_int(doc.get('total_samples'))} |\n"
        f"| competitor | `{c}` | {pair.get('competitor_image')} "
        f"| {pair.get('competitor_date')} | | | | |"
    )
    out.append("")
    horizons = pair.get("horizons") or list(pair["geomean_by_horizon"])
    out.append(
        "| geomean slowdown | overall" + "".join(f" | {h}" for h in horizons) + " |"
    )
    out.append("|---|--:" + "|--:" * len(horizons) + "|")
    for label, key in (
        ("cold", "cold_slowdown"),
        ("warm", "warm_slowdown"),
    ):
        cells = "".join(
            f" | {fmt_ratio(pair['geomean_by_horizon'][h][key])}" for h in horizons
        )
        out.append(f"| {label} | {fmt_ratio(pair[f'geomean_{key}'])}{cells} |")
    out.append("")
    out.append(
        f"| query | `{t}` cold ms | `{c}` cold ms | cold slowdown "
        f"| `{t}` warm ms | `{c}` warm ms | warm slowdown |"
    )
    out.append("|---|--:|--:|--:|--:|--:|--:|")
    for r in pair["queries"]:
        def cell(v, err):
            return "ERR" if err else fmt_ms(v)

        out.append(
            f"| `{r['query']}` "
            f"| {cell(r['target_cold_ms'], r['target_error'])} "
            f"| {cell(r['competitor_cold_ms'], r['competitor_error'])} "
            f"| {fmt_ratio(r['cold_slowdown'])} "
            f"| {cell(r['target_warm_ms'], r['target_error'])} "
            f"| {cell(r['competitor_warm_ms'], r['competitor_error'])} "
            f"| {fmt_ratio(r['warm_slowdown'])} |"
        )
    out.append("")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--root", required=True, help="repo root containing <system>/results/<size>/<date>/ trees")
    ap.add_argument("--target", required=True, help="system to compare everyone against")
    ap.add_argument("--out-dir", default=None, help="ignored; kept for compatibility")
    ap.add_argument("--date", default=None, help="pin one YYYYMMDD result date (default: newest per system)")
    ap.add_argument("--machine", default=os.environ.get("BENCH_MACHINE"))
    ap.add_argument(
        "--size",
        default=os.environ.get("BENCH_SIZE_PATH") or os.environ.get("BENCH_SIZE"),
        help="size profile letter or path key (default: from BENCH_SIZE / BENCH_SCALE)",
    )
    ap.add_argument(
        "--systems",
        default=os.environ.get("BENCH_SYSTEMS", ""),
        help="comma-separated systems to include (default: discover all)",
    )
    args = ap.parse_args()

    machine = args.machine or "local"
    if args.size:
        size = args.size
    else:
        _letter, _n, size = resolve_size_env()
    systems = [s for s in args.systems.replace(",", " ").split() if s] or None
    if systems and args.target not in systems:
        systems.append(args.target)
    results = discover_results(args.root, machine, size, systems, args.date)
    if not results:
        print(
            f"ERROR: no */results/{size}/*/{machine}.json found under {args.root}"
            + (f" for date {args.date}" if args.date else ""),
            file=sys.stderr,
        )
        sys.exit(2)

    doc = build(args.target, results)
    if not doc.get("size"):
        doc["size"] = size

    json.dump(doc, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    for pair in doc["competitors"]:
        print(
            f"{doc['target']} vs {pair['competitor']}: "
            f"geomean slowdown cold {fmt_ratio(pair['geomean_cold_slowdown'])} / "
            f"warm {fmt_ratio(pair['geomean_warm_slowdown'])} "
            f"over {pair['n_compared']} queries",
            file=sys.stderr,
        )


if __name__ == "__main__":
    main()
