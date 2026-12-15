#!/usr/bin/env python3
"""Per-query latency diff against the same system's previous run.

For each <system>/results/<size>/<date>/<machine>.json, prints a comparison
against the system's closest earlier date for the SAME machine. Does not
write files. Two cache postures:
  - cold = first run after server start (no query-level result reuse)
  - warm = fastest of the runs after the cold first run
Slowdown = current / previous (>1 means this run is slower), reported per
query plus overall / per-class geomeans, run-level ingest/storage deltas,
the queries whose latency dropped by at least 20% (--improvement-threshold),
and query error transitions (newly failing / newly passing).

Default scope is the newest date per system (or --date to pin one).
--all-dates reports every historical date. The first recorded date for a
machine prints that no previous run exists.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
from lib.compare import (
    cold_latency,
    combined_metric,
    fmt_int,
    geomean,
    short_err,
    warm_latency,
)
from lib.scale_size import resolve_size_env
from lib.target_compare import fmt_ms, fmt_ratio, infer_horizon

IMPROVEMENT_THRESHOLD = 0.80


def discover_run_dates(root, size, systems=None, machine=None):
    """Map (system, machine) -> sorted list of (date, path).

    Scans <root>/<system>/results/<size>/<YYYYMMDD>/<machine>.json, the same
    layout lib/compare.py reads.
    """
    runs = {}
    pattern = os.path.join(root, "*", "results", size, "*", "*.json")
    for path in glob.glob(pattern):
        parts = path.split(os.sep)
        backend, run_date, fname = parts[-5], parts[-2], parts[-1]
        mach = fname[: -len(".json")]
        if backend == "results" or not run_date.isdigit():
            continue
        if systems and backend not in systems:
            continue
        if machine and mach != machine:
            continue
        runs.setdefault((backend, mach), []).append((run_date, path))
    for key in runs:
        runs[key].sort()
    return runs


def load(path):
    with open(path) as f:
        return json.load(f)


def data_placement(data):
    """Time posture the run was measured under, used to gate comparisons.

    The dataset window is fixed in early 2024. A run is measured either by
    time-traveling the machine clock onto that window (``BENCH_TIME_SHIFT_S=0``,
    recorded as ``time_travel: true``) or by shifting the data forward to about
    "now" on a real clock. Recents-table routing and the cold-read environment
    differ between the two, so a per-query latency diff across postures is not
    like-for-like. Prefer the explicit ``time_travel`` flag; fall back to the
    recorded shift (0 -> time-travel, nonzero -> shifted) for older results.
    """
    flag = data.get("time_travel")
    if flag is True:
        return "time-travel"
    if flag is False:
        return "near-now-shift"
    shift = data.get("time_shift_s")
    if shift is None:
        return "unknown"
    return "time-travel" if shift == 0 else "near-now-shift"


def placements_comparable(prev, cur):
    """True when two runs share a time posture and may be diffed."""
    return data_placement(prev) == data_placement(cur)


def md_cell(v):
    """Escape pipes so free-text values cannot break a markdown table row."""
    return str(v).replace("|", "\\|") if v is not None else ""


def fmt_delta_pct(prev, cur):
    if not prev or cur is None:
        return "n/a"
    return f"{(cur - prev) / prev * 100:+.1f}%"


def fmt_gib(b):
    return "n/a" if b is None else f"{b / 2**30:,.1f}"


def bytes_per_sample(d):
    n, b = d.get("total_samples") or 0, d.get("data_size_bytes") or 0
    return (b / n) if n else None


def query_rows(prev, cur):
    """Per-query cold/warm rows in the current run's suite order."""
    pmap = {q["name"]: q for q in prev["queries"]}
    cmap = {q["name"]: q for q in cur["queries"]}
    names = [q["name"] for q in cur["queries"]]
    names += [q["name"] for q in prev["queries"] if q["name"] not in cmap]
    rows = []
    for name in names:
        cq, pq = cmap.get(name), pmap.get(name)
        c_ok = cq is not None and not cq.get("error")
        p_ok = pq is not None and not pq.get("error")
        row = {
            "query": name,
            "horizon": infer_horizon(cq or pq, name),
            "source": (cq or {}).get("source") or (pq or {}).get("source"),
            "cur_missing": cq is None,
            "prev_missing": pq is None,
            "cur_error": None if c_ok else (cq or {}).get("error"),
            "prev_error": None if p_ok else (pq or {}).get("error"),
        }
        for kind, extract in (("cold", cold_latency), ("warm", warm_latency)):
            c_s = extract(cq) if c_ok else None
            p_s = extract(pq) if p_ok else None
            row[f"cur_{kind}_ms"] = c_s * 1000 if c_s is not None else None
            row[f"prev_{kind}_ms"] = p_s * 1000 if p_s is not None else None
            row[f"{kind}_slowdown"] = (c_s / p_s) if (c_s and p_s) else None
        rows.append(row)
    return rows


def summarize(rows):
    horizons = []
    for r in rows:
        h = r["horizon"]
        if h and h not in horizons:
            horizons.append(h)

    def agg(subset):
        cold = geomean([r["cold_slowdown"] for r in subset if r["cold_slowdown"]])
        warm = geomean([r["warm_slowdown"] for r in subset if r["warm_slowdown"]])
        return {
            "cold_slowdown": cold,
            "warm_slowdown": warm,
            "combined_slowdown": combined_metric(cold, warm),
            "n_queries": sum(1 for r in subset if r["cold_slowdown"]),
        }

    return {
        "horizons": horizons,
        "overall": agg(rows),
        "by_horizon": {h: agg([r for r in rows if r["horizon"] == h]) for h in horizons},
    }


def improvements(rows, threshold=IMPROVEMENT_THRESHOLD):
    """Query/posture pairs whose slowdown is at or below the threshold."""
    found = []
    for r in rows:
        for posture in ("cold", "warm"):
            slowdown = r[f"{posture}_slowdown"]
            if slowdown is None or slowdown > threshold:
                continue
            found.append(
                {
                    "query": r["query"],
                    "horizon": r["horizon"],
                    "posture": posture,
                    "slowdown": slowdown,
                    "prev_ms": r[f"prev_{posture}_ms"],
                    "cur_ms": r[f"cur_{posture}_ms"],
                }
            )
    found.sort(key=lambda w: (w["slowdown"], w["query"], w["posture"]))
    return found


def comparison_payload(system, machine, prev, cur):
    rows = query_rows(prev, cur)
    summary = summarize(rows)

    def run_metadata(data):
        total = len(data.get("queries") or [])
        ok = sum(1 for query in data.get("queries") or [] if not query.get("error"))
        return {
            "date": data.get("date"),
            "version": data.get("version") or data.get("image"),
            "binary_source": data.get("binary_source"),
            "scale": data.get("scale"),
            "days": data.get("days"),
            "step": data.get("step"),
            "total_samples": data.get("total_samples"),
            "load_time_s": data.get("load_time_s"),
            "samples_per_sec": data.get("samples_per_sec"),
            "data_size_bytes": data.get("data_size_bytes"),
            "bytes_per_sample": bytes_per_sample(data),
            "promql_ok": ok,
            "promql_total": total,
            "data_placement": data_placement(data),
        }

    return {
        "system": system,
        "machine": machine,
        "previous": run_metadata(prev),
        "current": run_metadata(cur),
        "rows": rows,
        "summary": summary,
        "improvements": improvements(rows),
        "comparable": placements_comparable(prev, cur),
    }


def render_md(system, machine, prev, cur, rows, summary, threshold=IMPROVEMENT_THRESHOLD):
    out = []
    out.append(f"# `{system}` {cur.get('date')} vs previous run {prev.get('date')}\n")
    out.append(
        "| | run date | version | binary source | machine | scale | samples |\n"
        "|---|---|---|---|---|--:|--:|\n"
        f"| this run | {cur.get('date')} | {md_cell(cur.get('version') or cur.get('image'))} "
        f"| {md_cell(cur.get('binary_source'))} | `{machine}` | {cur.get('scale')} "
        f"| {fmt_int(cur.get('total_samples'))} |\n"
        f"| previous | {prev.get('date')} | {md_cell(prev.get('version') or prev.get('image'))} "
        f"| {md_cell(prev.get('binary_source'))} | `{machine}` | {prev.get('scale')} "
        f"| {fmt_int(prev.get('total_samples'))} |"
    )
    out.append("")
    if not placements_comparable(prev, cur):
        out.append(
            "> Not comparable: the previous run used the "
            f"`{data_placement(prev)}` time posture and this run used "
            f"`{data_placement(cur)}`. Recents-table routing and the cold-read "
            "environment differ between postures, so per-query slowdowns would "
            "not be like-for-like and are omitted. Diff against a previous run "
            "of the same posture instead."
        )
        out.append("")
        return "\n".join(out)
    if (prev.get("scale"), prev.get("total_samples")) != (
        cur.get("scale"),
        cur.get("total_samples"),
    ):
        out.append(
            "> The runs used different size profiles "
            f"(scale {prev.get('scale')} / {fmt_int(prev.get('total_samples'))} samples "
            f"vs scale {cur.get('scale')} / {fmt_int(cur.get('total_samples'))}); "
            "deltas are not like-for-like."
        )
        out.append("")
    out.append("| ingest / storage | previous | this run | delta |")
    out.append("|---|--:|--:|--:|")
    for label, key, fmt in (
        ("load time s", "load_time_s", lambda v: "n/a" if v is None else f"{v:,.0f}"),
        ("ingest samples/s", "samples_per_sec", fmt_int),
        ("data size GiB", "data_size_bytes", fmt_gib),
    ):
        p, c = prev.get(key), cur.get(key)
        out.append(f"| {label} | {fmt(p)} | {fmt(c)} | {fmt_delta_pct(p, c)} |")
    p_bps, c_bps = bytes_per_sample(prev), bytes_per_sample(cur)
    out.append(
        f"| bytes/sample | {'n/a' if p_bps is None else f'{p_bps:.2f}'} "
        f"| {'n/a' if c_bps is None else f'{c_bps:.2f}'} "
        f"| {fmt_delta_pct(p_bps, c_bps)} |"
    )
    out.append("")

    horizons = summary["horizons"]
    out.append(
        "| geomean slowdown vs previous | overall"
        + "".join(f" | {h}" for h in horizons)
        + " |"
    )
    out.append("|---|--:" + "|--:" * len(horizons) + "|")
    for label, key in (
        ("cold", "cold_slowdown"),
        ("warm", "warm_slowdown"),
        ("combined", "combined_slowdown"),
    ):
        cells = "".join(
            f" | {fmt_ratio(summary['by_horizon'][h][key])}" for h in horizons
        )
        out.append(f"| {label} | {fmt_ratio(summary['overall'][key])}{cells} |")
    out.append("")
    out.append("> Slowdown = this run / previous run; above 1x this run is slower.")
    out.append("")

    if summary["overall"]["n_queries"] == 0:
        out.append(
            "> The two runs share no comparable queries "
            "(the query suite changed between them)."
        )
        out.append("")

    out.append(
        "| query | class | prev cold ms | cold ms | cold slowdown "
        "| prev warm ms | warm ms | warm slowdown |"
    )
    out.append("|---|---|--:|--:|--:|--:|--:|--:|")
    for r in rows:
        def cell(v, missing, err):
            return "—" if missing else ("ERR" if err else fmt_ms(v))

        out.append(
            f"| `{r['query']}` | {r['horizon'] or ''} "
            f"| {cell(r['prev_cold_ms'], r['prev_missing'], r['prev_error'])} "
            f"| {cell(r['cur_cold_ms'], r['cur_missing'], r['cur_error'])} "
            f"| {fmt_ratio(r['cold_slowdown'])} "
            f"| {cell(r['prev_warm_ms'], r['prev_missing'], r['prev_error'])} "
            f"| {cell(r['cur_warm_ms'], r['cur_missing'], r['cur_error'])} "
            f"| {fmt_ratio(r['warm_slowdown'])} |"
        )
    out.append("")

    pct = int(round((1 - threshold) * 100))
    wins = improvements(rows, threshold)
    out.append(f"## Queries with at least {pct}% lower latency")
    out.append("")
    if not wins:
        out.append(
            f"> No query reached {pct}% lower latency on cold or warm "
            f"(slowdown <= {threshold:.2f}x)."
        )
        out.append("")
    else:
        out.append("| query | class | posture | prev ms | ms | slowdown |")
        out.append("|---|---|---|--:|--:|--:|")
        for w in wins:
            out.append(
                f"| `{w['query']}` | {w['horizon'] or ''} | {w['posture']} "
                f"| {fmt_ms(w['prev_ms'])} | {fmt_ms(w['cur_ms'])} "
                f"| {fmt_ratio(w['slowdown'])} |"
            )
        out.append("")

    added = [r["query"] for r in rows if r["prev_missing"] and not r["cur_missing"]]
    removed = [r["query"] for r in rows if r["cur_missing"] and not r["prev_missing"]]
    if added or removed:
        out.append("## Suite changes")
        out.append("")
        if added:
            out.append(
                f"- {len(added)} added: " + ", ".join(f"`{q}`" for q in added)
            )
        if removed:
            out.append(
                f"- {len(removed)} removed: " + ", ".join(f"`{q}`" for q in removed)
            )
        out.append("")

    # Error transitions only make sense for queries present in both runs.
    both = [r for r in rows if not r["cur_missing"] and not r["prev_missing"]]
    newly_failing = [r for r in both if r["cur_error"] and not r["prev_error"]]
    newly_passing = [r for r in both if r["prev_error"] and not r["cur_error"]]
    still_failing = [r for r in both if r["cur_error"] and r["prev_error"]]
    if newly_failing or newly_passing:
        out.append("## Error transitions")
        out.append("")
        for label, subset, err_key in (
            ("Newly failing", newly_failing, "cur_error"),
            ("Newly passing (previous error shown)", newly_passing, "prev_error"),
        ):
            if subset:
                out.append(f"{label}:")
                out.append("")
                for r in subset:
                    out.append(f"- `{r['query']}`: {short_err(r[err_key], 160)}")
                out.append("")
    if still_failing:
        out.append(f"> {len(still_failing)} queries fail in both runs.")
        out.append("")
    return "\n".join(out)


def render_stub_md(system, machine, cur):
    return (
        f"# `{system}` {cur.get('date')} vs previous run\n\n"
        f"No earlier `{machine}` run of `{system}` exists; nothing to diff.\n"
    )


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--root", required=True, help="repo root containing <system>/results/<size>/<date>/ trees")
    ap.add_argument(
        "--systems",
        default=os.environ.get("BENCH_SYSTEMS", ""),
        help="systems to include, space/comma separated (default: discover all)",
    )
    ap.add_argument("--date", default=None, help="pin one YYYYMMDD result date (default: newest per system)")
    ap.add_argument("--machine", default=os.environ.get("BENCH_MACHINE") or None)
    ap.add_argument(
        "--size",
        default=os.environ.get("BENCH_SIZE_PATH") or os.environ.get("BENCH_SIZE"),
        help="size profile letter or path key (default: from BENCH_SIZE / BENCH_SCALE)",
    )
    ap.add_argument(
        "--all-dates",
        action="store_true",
        help="report a diff for every historical date dir, not just the newest",
    )
    ap.add_argument(
        "--improvement-threshold",
        type=float,
        default=IMPROVEMENT_THRESHOLD,
        help="list queries whose slowdown is at or below this ratio",
    )
    args = ap.parse_args()

    if args.size:
        size = args.size
    else:
        _letter, _n, size = resolve_size_env()
    systems = [s for s in args.systems.replace(",", " ").split() if s] or None
    runs = discover_run_dates(args.root, size, systems, args.machine)
    if not runs:
        print(f"ERROR: no */results/{size}/*/*.json found under {args.root}", file=sys.stderr)
        sys.exit(2)

    wrote = 0
    for (system, machine), dated in sorted(runs.items()):
        # Placement per date, computed once, so a diff only ever pairs runs
        # measured under the same time posture (see data_placement).
        places = [data_placement(load(p)) for _d, p in dated]
        if args.all_dates:
            targets = list(range(len(dated)))
        elif args.date:
            targets = [i for i, (d, _) in enumerate(dated) if d == args.date]
        else:
            targets = [len(dated) - 1]
        for i in targets:
            date, path = dated[i]
            cur = load(path)
            prev_j = next(
                (j for j in range(i - 1, -1, -1) if places[j] == places[i]), None
            )
            if prev_j is None:
                if i == 0:
                    line = f"{system} {date} ({machine}): no previous run"
                else:
                    line = (
                        f"{system} {date} ({machine}): no previous run with the "
                        f"same time posture ({places[i]})"
                    )
            else:
                prev = load(dated[prev_j][1])
                rows = query_rows(prev, cur)
                summary = summarize(rows)
                o = summary["overall"]
                line = (
                    f"{system} {date} vs {dated[prev_j][0]} ({machine}): "
                    f"geomean slowdown cold {fmt_ratio(o['cold_slowdown'])} / "
                    f"warm {fmt_ratio(o['warm_slowdown'])} "
                    f"over {o['n_queries']} queries"
                )
            wrote += 1
            print(line)
    if not wrote:
        print("ERROR: nothing matched the requested scope", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
