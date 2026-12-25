#!/usr/bin/env python3
"""N-way aggregator for the timeseries benchmark.

Reads <system>/results/<size>/<YYYYMMDD>/<machine>.json (the newest date per
system unless --date pins one) and writes dashboard.json under --out-dir.
Used by lib/site_build.py. Sizes never mix.

Prometheus is the value-compare reference when present. Systems that errored
on a query are reported in the compatibility matrix; that is not a hard fail
unless --strict.
"""

from __future__ import annotations

import argparse
import glob
import html
import json
import math
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
from lib import prom_io
from lib.host_hardware import instance_type_from_machine
from lib.scale_size import (
    PROFILES,
    SIZE_ORDER,
    default_step_for_size,
    load_size_config,
    resolve_size_env,
)


CROSS_CHECKS = [
    (
        "t3_panel_cpu_utilisation",
        "t3_panel_node_cpu_utilisation_raw",
        "cluster:node_cpu:ratio_rate5m == 1 - avg(rate(node_cpu_seconds_total{mode=idle}))",
    ),
]

# VictoriaMetrics backends speak MetricsQL, so same-shape value_hash
# differences from Prometheus are expected for these entries.
METRICSQL_BACKENDS = frozenset(
    {
        "victoriametrics-single",
        "victoriametrics-cluster",
    }
)


def is_metricsql_backend(backend: str) -> bool:
    """True for a MetricsQL system, given a system name or a board entry id."""
    return entry_backend(backend) in METRICSQL_BACKENDS


def load(path):
    with open(path) as f:
        return json.load(f)


def min_latency(q):
    """Fastest of all recorded runs."""
    latencies = [value for value in (q.get("latencies") or []) if value is not None]
    return min(latencies) if latencies else None


def cold_latency(q):
    """Run 1 after the per-query topology restart and host cache drop."""
    return q["latencies"][0] if q.get("latencies") else None


def warm_latency(q):
    """Fastest of the runs after the cold first run.

    Falls back to the sole recorded latency when fewer than two runs exist.
    """
    lats = q.get("latencies") or []
    warm = [value for value in lats[1:] if value is not None]
    if warm:
        return min(warm)
    if len(lats) == 1 and lats[0] is not None:
        return lats[0]
    return None


# Cushion (seconds) so sub-10ms queries do not dominate the ratio.
RELATIVE_TIME_ADD_S = 0.01
MISSING_RESULT_FLOOR_S = 300.0
MISSING_RESULT_PENALTY = 2.0

TRUE_COLD_POSTURE = "true-cold"


def combined_metric(cold, warm):
    """Geometric mean of a cold and a warm value (latency or ratio)."""
    if not cold or not warm:
        return None
    return math.sqrt(cold * warm)


def geomean(values):
    vals = [v for v in values if v and v > 0]
    if not vals:
        return None
    return math.exp(sum(math.log(v) for v in vals) / len(vals))


def missing_query_penalty_s(successful_times_s):
    """Penalty latency for a missing or errored query (seconds)."""
    floor = MISSING_RESULT_FLOOR_S
    if successful_times_s:
        floor = max(floor, max(successful_times_s))
    return MISSING_RESULT_PENALTY * floor


def relative_query_ratio(curr_s, baseline_s):
    """(cushion + t) / (cushion + baseline); both times in seconds."""
    if curr_s is None or baseline_s is None or baseline_s <= 0:
        return None
    return (RELATIVE_TIME_ADD_S + curr_s) / (RELATIVE_TIME_ADD_S + baseline_s)


def relative_geomean_for_backend(rows, backends, backend, key, query_names=None):
    """Relative geomean for one backend and latency key.

    key is ``cold_s`` or ``warm_s``. When query_names is set, only those
    queries enter the geomean (per-class relative). Missing or errored
    queries take the penalty based on that backend's other successful
    times across the full suite.
    """
    names = query_names if query_names is not None else [r["name"] for r in rows]
    row_by_name = {r["name"]: r for r in rows}

    successful = []
    for r in rows:
        info = r["backends"].get(backend) or {}
        if info.get("ok") and info.get(key) is not None:
            successful.append(info[key])
    penalty_s = missing_query_penalty_s(successful)

    ratios = []
    for name in names:
        r = row_by_name.get(name)
        if r is None:
            continue
        baseline = None
        for b in backends:
            info = r["backends"].get(b) or {}
            if not info.get("ok"):
                continue
            t = info.get(key)
            if t is not None and (baseline is None or t < baseline):
                baseline = t
        if baseline is None:
            continue
        info = r["backends"].get(backend) or {}
        if info.get("ok") and info.get(key) is not None:
            curr = info[key]
        else:
            curr = penalty_s
        ratio = relative_query_ratio(curr, baseline)
        if ratio is not None:
            ratios.append(ratio)
    return geomean(ratios)


def fmt_ms(seconds):
    return "n/a" if seconds is None else f"{seconds * 1000:.2f}"


def fmt_int(n):
    return "n/a" if n is None else f"{int(n):,}"


def short_err(e, n=80):
    if not e:
        return ""
    e = " ".join(str(e).split())
    return e if len(e) <= n else e[: n - 1] + "…"


def bytes_per_sample(res):
    n = res.get("total_samples") or 0
    b = res.get("data_size_bytes") or 0
    return (b / n) if n else None


def software_version(raw):
    """Numeric version from a result image, version, or binary field."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    if text.startswith("/") or text.startswith("./") or "\\" in text:
        return None
    match = re.search(r"(?i)\bversion\s+(\d+(?:\.\d+)+)", text)
    if match:
        return match.group(1)
    match = re.search(r"\d+(?:\.\d+)+", text)
    if match:
        return match.group(0)
    return None


def _all_values(data):
    vals = []
    if not isinstance(data, dict):
        return vals
    for series in data.get("result", []) or []:
        if "value" in series:
            vals.append(float(series["value"][1]))
        for pair in series.get("values", []) or []:
            vals.append(float(pair[1]))
    return sorted(vals)


def values_equal(d1, d2, eps, rel_eps):
    v1, v2 = _all_values(d1), _all_values(d2)
    if len(v1) != len(v2):
        return False, f"value count {len(v1)} vs {len(v2)}"
    for a, b in zip(v1, v2):
        if not prom_io.value_close_to(a, b, eps, rel_eps):
            return False, f"{a} vs {b}"
    return True, ""


ENTRY_SEP = "@"

# A previous machine joins the board only when a round, not a one-off, ran on it.
PREVIOUS_MACHINE_MIN_SYSTEMS = 2


def entry_key(backend, machine):
    """Board entry id for one system on one machine."""
    return f"{backend}{ENTRY_SEP}{machine}"


def entry_backend(entry):
    """System name of a board entry id (``prometheus@m7g-4xlarge`` -> ``prometheus``)."""
    return str(entry).split(ENTRY_SEP, 1)[0]


def entry_machine(entry):
    """Machine label of a board entry id, or None for a bare system name."""
    parts = str(entry).split(ENTRY_SEP, 1)
    return parts[1] if len(parts) == 2 else None


def discover_results(root, machine, size, systems=None, date=None):
    """Return ordered list of (entry, path, data).

    Scans <root>/<system>/results/<size>/<YYYYMMDD>/<machine>.json. A system's
    entry is its newest date directory (or `date` when pinned). History stays
    on disk; only the selected date participates in the aggregates.

    `machine` is one label or a list of labels. With one label the entry id is
    the bare system name. With several the id is ``<system>@<machine>``, and a
    system is taken from the first label it ran on, so a board holds one entry
    per system on its newest machine.
    """
    machines = [machine] if isinstance(machine, str) else list(machine)
    composite = len(machines) > 1
    taken = set()
    out = []
    for label in machines:
        found = {}  # backend -> (date, path)
        pattern = os.path.join(root, "*", "results", size, "*", f"{label}.json")
        for path in glob.glob(pattern):
            parts = path.split(os.sep)
            backend, run_date = parts[-5], parts[-2]
            if systems and backend not in systems:
                continue
            if date and run_date != date:
                continue
            prev = found.get(backend)
            if prev is None or run_date > prev[0]:
                found[backend] = (run_date, path)
        order = systems or sorted(found.keys())
        # Prefer prometheus first for reference, then others in given/discovered order.
        if "prometheus" in found and "prometheus" in order:
            order = ["prometheus"] + [s for s in order if s != "prometheus"]
        for backend in order:
            if backend not in found or backend in taken:
                continue
            taken.add(backend)
            path = found[backend][1]
            entry = entry_key(backend, label) if composite else backend
            out.append((entry, path, load(path)))
    return out


def result_machines(root, size, systems=None, date=None):
    """Return {machine: newest date} over <root>/<system>/results/<size>/."""
    machines = {}
    for machine, (run_date, _backends) in _machine_stats(
        root, size, systems, date
    ).items():
        machines[machine] = run_date
    return machines


def _machine_stats(root, size, systems=None, date=None):
    """Return {machine: (newest date, set of systems)} for one size."""
    stats = {}
    pattern = os.path.join(root, "*", "results", size, "*", "*.json")
    for path in glob.glob(pattern):
        parts = path.split(os.sep)
        backend, run_date = parts[-5], parts[-2]
        if systems and backend not in systems:
            continue
        if date and run_date != date:
            continue
        machine = os.path.splitext(parts[-1])[0]
        newest, backends = stats.setdefault(machine, ("", set()))
        backends.add(backend)
        stats[machine] = (max(newest, run_date), backends)
    return stats


def board_machines(root, size, machine, systems=None, date=None):
    """Return the machine labels the board for `size` publishes, newest first.

    The size profile machine plus the machine of the previous round, so a size
    that is moving to new hardware keeps both on one board.
    """
    stats = _machine_stats(root, size, systems, date)
    if not stats:
        return [machine]
    out = [machine] if machine in stats else []
    previous = sorted(
        (
            (run_date, len(backends), label)
            for label, (run_date, backends) in stats.items()
            if label != machine and len(backends) >= PREVIOUS_MACHINE_MIN_SYSTEMS
        ),
        reverse=True,
    )
    if previous:
        out.append(previous[0][2])
    if out:
        return out
    # No round qualifies: keep the newest label so the size stays published.
    ranked_all = sorted(
        ((run_date, len(backends), label) for label, (run_date, backends) in stats.items()),
        reverse=True,
    )
    return [ranked_all[0][2]]


def resolve_board_machine(root, size, machine, systems=None, date=None):
    """Return the primary machine label of the board for `size`.

    A size profile can point at new hardware before the first run on it
    exists. Publishing the previous round keeps the board populated until
    the new round lands, so fall back to the machine of the newest run.
    """
    machines = result_machines(root, size, systems, date)
    if machine in machines or not machines:
        return machine
    ranked = sorted(machines.items(), key=lambda kv: (kv[1], kv[0]), reverse=True)
    return ranked[0][0]


def classify_mismatch(backend, reason):
    """Split fingerprint mismatches into cardinality vs value-hash kinds.

    VictoriaMetrics MetricsQL intentionally differs from Prometheus on some
    rate()/lookbehind semantics; same-shape hash diffs are labeled as such
    rather than treated as load/query failures.
    """
    reason = reason or ""
    if reason.startswith("num_series") or reason.startswith("num_values"):
        kind = "cardinality"
    elif reason.startswith("sha256"):
        kind = "value_hash"
    else:
        kind = "other"
    if is_metricsql_backend(backend) and kind == "value_hash":
        return (
            kind,
            "MetricsQL semantic difference (rate lookbehind / no extrapolation)",
        )
    return kind, kind


def build_matrix(results, eps, rel_eps):
    """results: list of (entry, path, data)."""
    by_backend = {b: d for b, _, d in results}
    backends = [b for b, _, _ in results]
    ref_name = next(
        (b for b in backends if entry_backend(b) == "prometheus"), backends[0]
    )
    ref = by_backend[ref_name]

    # Union of query names in first-seen order (prefer ref order).
    names = [q["name"] for q in ref["queries"]]
    seen = set(names)
    for b in backends:
        for q in by_backend[b]["queries"]:
            if q["name"] not in seen:
                names.append(q["name"])
                seen.add(q["name"])

    qmaps = {b: {q["name"]: q for q in by_backend[b]["queries"]} for b in backends}

    rows = []
    errors = []
    mismatches = []
    for name in names:
        row = {"name": name, "backends": {}}
        ref_q = qmaps[ref_name].get(name)
        row["type"] = (ref_q or {}).get("type")
        row["source"] = (ref_q or {}).get("source")
        row["horizon"] = (ref_q or {}).get("horizon")
        # Infer horizon from name when results predate the horizon header.
        if not row["horizon"]:
            for h in ("1h", "24h", "7d", "30d"):
                if f"_{h}_" in name or name.endswith(f"_{h}"):
                    row["horizon"] = h
                    break
        for b in backends:
            q = qmaps[b].get(name)
            err = None if q is None else q.get("error")
            if q is None:
                err = "missing from results"
            ok = q is not None and not err
            if err:
                errors.append((b, name, err))
            warm = warm_latency(q) if q else None
            cold = cold_latency(q) if q else None
            match = None
            reason = ""
            if ok and ref_q and not ref_q.get("error") and b != ref_name:
                # Prefer fingerprints (default for large runs); fall back to full data.
                qfp, rfp = q.get("data_fingerprint"), ref_q.get("data_fingerprint")
                if qfp and rfp:
                    from lib.query_runner import fingerprints_equal

                    match, reason = fingerprints_equal(qfp, rfp)
                elif q.get("data") is not None and ref_q.get("data") is not None:
                    match, reason = prom_io.http_api_data_close_to(
                        q.get("data"), ref_q.get("data"), eps, rel_eps
                    )
                else:
                    match, reason = None, "no fingerprint or data to compare"
                if match is False:
                    kind, label = classify_mismatch(b, reason)
                    mismatches.append(
                        {
                            "backend": b,
                            "query": name,
                            "reason": reason,
                            "kind": kind,
                            "label": label,
                        }
                    )
            elif b == ref_name and ok:
                match = True
                reason = "reference"
            row["backends"][b] = {
                "ok": ok,
                "error": err,
                "cold_s": cold,
                "warm_s": warm,
                "match": match,
                "reason": reason,
            }
        rows.append(row)

    cross = []
    ref_qmap = qmaps[ref_name]
    for recorded, raw, desc in CROSS_CHECKS:
        rq, wq = ref_qmap.get(recorded), ref_qmap.get(raw)
        if not rq or not wq or rq.get("error") or wq.get("error"):
            cross.append(
                {
                    "recorded": recorded,
                    "raw": raw,
                    "desc": desc,
                    "ok": None,
                    "detail": f"skipped (missing/errored on {ref_name})",
                }
            )
            continue
        # Cross-checks need full value payloads (different queries). Fingerprints alone skip.
        if rq.get("data") is not None and wq.get("data") is not None:
            ok, detail = values_equal(rq.get("data"), wq.get("data"), eps, rel_eps)
        else:
            ok, detail = None, "skipped (need --store-full-data for cross-check)"
        cross.append(
            {"recorded": recorded, "raw": raw, "desc": desc, "ok": ok, "detail": detail}
        )

    return rows, errors, mismatches, cross, ref_name


def render_leaderboard(results, rows, ref_name):
    backends = [b for b, _, _ in results]
    by_backend = {b: d for b, _, d in results}

    # Absolute geomeans stay on the common-ok set (diagnostic only).
    common_ok = []
    for r in rows:
        if all(r["backends"].get(b, {}).get("ok") for b in backends):
            common_ok.append(r["name"])

    primary = results[0][2]
    machines = []
    for _b, _path, d in results:
        label = d.get("machine")
        if label and label not in machines:
            machines.append(label)

    board = {
        "machine": primary.get("machine"),
        "machines": machines,
        "size": primary.get("scale_size") or primary.get("size"),
        "scale": primary.get("scale"),
        "step": primary.get("step") or primary.get("scrape_step"),
        "days": primary.get("days"),
        "total_samples": primary.get("total_samples"),
        "reference": ref_name,
        "systems": [],
        "common_ok_queries": common_ok,
        "query_posture": TRUE_COLD_POSTURE,
        "scoring": {
            "rank_by": "relative_cold",
            "time_add_s": RELATIVE_TIME_ADD_S,
            "missing_floor_s": MISSING_RESULT_FLOOR_S,
            "missing_penalty": MISSING_RESULT_PENALTY,
            "warm": "min of runs after cold",
        },
    }

    # Per-horizon query sets (never mix horizons in one absolute geomean).
    horizons = []
    for r in rows:
        h = r.get("horizon")
        if h and h not in horizons:
            horizons.append(h)
    all_by_horizon = {h: [] for h in horizons}
    for r in rows:
        h = r.get("horizon")
        if h:
            all_by_horizon[h].append(r["name"])

    row_by_name = {r["name"]: r for r in rows}

    def _lats_for(b, names, key):
        out = []
        for name in names:
            r = row_by_name.get(name)
            if r is None:
                continue
            v = r["backends"][b].get(key)
            if v is not None:
                out.append(v)
        return out

    def _geomeans(b, names):
        """Cold / warm absolute geomeans (ms) over the given queries."""
        cold = geomean(_lats_for(b, names, "cold_s"))
        warm = geomean(_lats_for(b, names, "warm_s"))
        return {
            "cold_ms": (cold * 1000) if cold else None,
            "warm_ms": (warm * 1000) if warm else None,
        }

    for b, _, d in results:
        overall = _geomeans(b, common_ok)
        rel_cold = relative_geomean_for_backend(rows, backends, b, "cold_s")
        rel_warm = relative_geomean_for_backend(rows, backends, b, "warm_s")
        support = sum(1 for r in rows if r["backends"].get(b, {}).get("ok"))
        per_h = {}
        for h in horizons:
            h_names = all_by_horizon.get(h) or []
            ok_names = [
                n for n in h_names
                if row_by_name[n]["backends"].get(b, {}).get("ok")
            ]
            cell = _geomeans(b, ok_names)
            cell["cold_rel"] = relative_geomean_for_backend(
                rows, backends, b, "cold_s", query_names=h_names
            )
            cell["warm_rel"] = relative_geomean_for_backend(
                rows, backends, b, "warm_s", query_names=h_names
            )
            cell.update(
                {
                    "n_queries": len(ok_names),
                    "n_horizon_queries": len(h_names),
                    "partial": len(ok_names) < len(h_names),
                }
            )
            per_h[h] = cell
        image = d.get("image") or d.get("version") or d.get("binary")
        board["systems"].append(
            {
                "entry": b,
                "backend": entry_backend(b),
                "date": d.get("date"),
                "image": image,
                "version": software_version(image),
                "load_time_s": d.get("load_time_s"),
                "samples_per_sec": d.get("samples_per_sec"),
                "data_size_bytes": d.get("data_size_bytes"),
                "bytes_per_sample": bytes_per_sample(d),
                "storage_accounting": d.get("storage_accounting"),
                "promql_ok": support,
                "promql_total": len(rows),
                "relative_cold": rel_cold,
                "relative_warm": rel_warm,
                "geomean_cold_ms": overall["cold_ms"],
                "geomean_warm_ms": overall["warm_ms"],
                "n_common_queries": len(common_ok),
                "geomean_by_horizon": per_h,
                "machine": d.get("machine"),
                "instance_type": (d.get("host") or {}).get("instance_type"),
                "host": d.get("host"),
            }
        )
    board["horizons"] = horizons
    board["queries_by_horizon"] = all_by_horizon
    if not board.get("step") and board.get("size"):
        board["step"] = default_step_for_size(board["size"])

    # Rank by cold relative geomean (lower better).
    ranked = sorted(
        board["systems"],
        key=lambda s: (
            s["relative_cold"] is None,
            s["relative_cold"] or 0,
        ),
    )
    for i, s in enumerate(ranked, 1):
        s["rank"] = i
    board["systems"] = ranked
    return board


def _fmt_gm(v):
    return f"{v:.2f}" if v is not None else "n/a"


def _fmt_rel(v):
    return f"{v:.3f}" if v is not None else "n/a"


def board_machine_label(board):
    """``m7g-4xlarge`` or ``m7g-4xlarge + c6a-4xlarge`` for a board header."""
    machines = [m for m in (board.get("machines") or []) if m]
    if not machines:
        return board.get("machine")
    return " + ".join(machines)


def system_label(system):
    """System name, qualified by machine when the board carries more than one."""
    machine = entry_machine(system.get("entry") or "")
    name = system.get("backend") or system.get("entry")
    return f"{name} ({machine})" if machine else name


def render_leaderboard_md(board):
    out = []
    out.append("# ClickBench timeseries leaderboard\n")
    out.append(
        f"- machine: `{board_machine_label(board)}` | size: `{board.get('size')}` "
        f"| scale: `{board.get('scale')}` "
        f"| days: `{board.get('days')}` | samples: `{fmt_int(board.get('total_samples'))}`"
    )
    out.append(f"- value reference: `{board.get('reference')}`")
    n_queries = board["systems"][0]["promql_total"] if board.get("systems") else 0
    out.append(
        f"- relative scores over {n_queries} suite queries "
        f"(ClickBench-style: `(10ms + t) / (10ms + best)`; "
        f"missing queries penalized as `2 * max(300s, max other t)`)"
    )
    out.append(
        f"- absolute ms geomeans over {len(board.get('common_ok_queries') or [])} "
        f"queries all systems executed successfully (diagnostic only)"
    )
    out.append(
        "- cold = run 1 after the complete topology restart and host cache "
        "drop; warm = fastest of runs 2 and 3. Rank is by cold relative.\n"
    )
    out.append(
        "| rank | system | run date | cold rel | warm rel | cold ms | warm ms | "
        "ingest samples/s | bytes/sample | PromQL ok | storage |"
    )
    out.append("|---:|---|---|--:|--:|--:|--:|--:|--:|--:|---|")
    for s in board["systems"]:
        bps = (
            f"{s['bytes_per_sample']:.2f}"
            if s.get("bytes_per_sample") is not None
            else "n/a"
        )
        out.append(
            f"| {s['rank']} | `{system_label(s)}` | {s.get('date') or 'n/a'} "
            f"| {_fmt_rel(s.get('relative_cold'))} "
            f"| {_fmt_rel(s.get('relative_warm'))} "
            f"| {_fmt_gm(s.get('geomean_cold_ms'))} "
            f"| {_fmt_gm(s.get('geomean_warm_ms'))} | "
            f"{fmt_int(s.get('samples_per_sec'))} | {bps} | "
            f"{s['promql_ok']}/{s['promql_total']} | `{s.get('storage_accounting')}` |"
        )
    out.append("")

    horizons = board.get("horizons") or []
    if horizons:
        for label, rel_key, ms_key in (
            ("cold", "cold_rel", "cold_ms"),
            ("warm", "warm_rel", "warm_ms"),
        ):
            out.append(f"## Per-class {label} (relative and absolute ms)\n")
            out.append("| system | " + " | ".join(horizons) + " |")
            out.append("|---|" + "--:|" * len(horizons))
            for s in board["systems"]:
                per_h = s.get("geomean_by_horizon") or {}
                cells = []
                for h in horizons:
                    cell = per_h.get(h) or {}
                    rel, ms = cell.get(rel_key), cell.get(ms_key)
                    if rel is None and ms is None:
                        cells.append("n/a")
                    else:
                        star = "\\*" if cell.get("partial") else ""
                        cells.append(f"{_fmt_rel(rel)} ({_fmt_gm(ms)} ms){star}")
                out.append(f"| `{system_label(s)}` | " + " | ".join(cells) + " |")
            out.append("")
        out.append(
            "> Both class tables use the same ClickBench ratio formula over "
            "that class's queries (missing queries penalized) for the relative "
            "value. Absolute ms in parentheses are per-system geomeans over "
            "the class queries that system answered; `*` marks partial "
            "coverage. Do not compare absolute ms across classes.\n"
        )
    out.append(
        "> Rank uses cold relative time (lower is better; `1.000` would mean "
        "fastest on every query). Absolute ms columns are common-ok geomeans "
        "for wall-clock context and do not determine rank.\n"
    )
    out.append(
        "> Before each query, the adapter stops its complete topology, runs "
        "`sync`, drops host caches, restarts the topology over settled data, "
        "waits for health checks, then runs `sync` and drops host caches "
        "again. Cold is run 1. Warm is the fastest of runs 2 and 3. Query "
        "result caches are disabled.\n"
    )
    out.append(
        "> Storage bytes are not directly comparable across systems; "
        "see `storage_accounting` and [FAIRNESS.md](../../FAIRNESS.md).\n"
    )
    out.append(
        "> Each system runs alone on its machine during its timed window. "
        "See [FAIRNESS.md](../../FAIRNESS.md).\n"
    )
    return "\n".join(out)


def render_comparison_md(
    results, rows, errors, mismatches, cross, ref_name, eps, rel_eps, size=None
):
    backends = [b for b, _, _ in results]
    by_backend = {b: d for b, _, d in results}
    out = []
    out.append("# ClickBench timeseries comparison\n")
    sample = next(iter(by_backend.values()))
    size_label = size or sample.get("scale_size") or sample.get("size")
    out.append(
        f"- machine: `{sample.get('machine')}` | size: `{size_label}` "
        f"| scale: `{sample.get('scale')}` "
        f"| days: `{sample.get('days')}` | samples: `{fmt_int(sample.get('total_samples'))}`"
    )
    out.append(f"- systems: {', '.join(f'`{b}`' for b in backends)}")
    out.append(f"- value reference: `{ref_name}`")
    out.append(f"- tolerance: abs `{eps}` + rel `{rel_eps}`\n")

    out.append("## PromQL result comparison\n")
    header = "| query | " + " | ".join(backends) + " | vs " + ref_name + " |"
    sep = "|---|" + "|".join(["---"] * len(backends)) + "|:--:|"
    out.append(header)
    out.append(sep)
    for r in rows:
        cells = []
        for b in backends:
            info = r["backends"].get(b, {})
            if info.get("ok"):
                cells.append("ok")
            else:
                cells.append(f"ERR: {short_err(info.get('error'))}")
        # Match summary vs ref for non-ref systems
        marks = []
        for b in backends:
            if b == ref_name:
                continue
            info = r["backends"].get(b, {})
            m = info.get("match")
            if m is True:
                marks.append("=")
            elif m is False:
                kind, _ = classify_mismatch(b, info.get("reason") or "")
                if is_metricsql_backend(b) and kind == "value_hash":
                    marks.append("≈")  # MetricsQL semantic diff, same shape
                else:
                    marks.append("diff")
            else:
                marks.append("n/a")
        mark = "/".join(marks) if marks else "n/a"
        out.append(f"| `{r['name']}` | " + " | ".join(cells) + f" | {mark} |")
    out.append("")
    out.append(
        "> Each mark compares returned series and values with the reference: "
        "`=` same result, `≈` documented MetricsQL semantic difference with the "
        "same shape, `diff` different series count, point count, or values, "
        "`n/a` not compared\n"
    )

    out.append("## Ingest throughput\n")
    out.append("| backend | load time (s) | samples/sec |")
    out.append("|---|--:|--:|")
    for b, _, d in results:
        out.append(f"| `{b}` | {d['load_time_s']:.3f} | {fmt_int(d['samples_per_sec'])} |")
    out.append("")

    out.append("## Storage footprint\n")
    out.append("| backend | bytes | bytes/sample | accounting |")
    out.append("|---|--:|--:|---|")
    for b, _, d in results:
        bps = bytes_per_sample(d)
        bps_s = f"{bps:.2f}" if bps is not None else "n/a"
        out.append(
            f"| `{b}` | {fmt_int(d.get('data_size_bytes'))} | {bps_s} | "
            f"`{d.get('storage_accounting')}` |"
        )
    out.append("")

    for title, key in (
        ("## PromQL cold latency (run 1, ms)\n", "cold_s"),
        ("## PromQL warm latency (fastest post-cold run, ms)\n", "warm_s"),
    ):
        out.append(title)
        out.append("| query | " + " | ".join(backends) + " |")
        out.append("|---|" + "|".join(["--:"] * len(backends)) + "|")
        for r in rows:
            cells = [fmt_ms(r["backends"].get(b, {}).get(key)) for b in backends]
            out.append(f"| `{r['name']}` | " + " | ".join(cells) + " |")
        out.append("")

    if ref_name == "prometheus":
        out.append(f"## Recorded-vs-raw cross-check ({ref_name})\n")
        out.append("| recorded | raw expression | equal |")
        out.append("|---|---|:--:|")
        for c in cross:
            mark = "yes" if c["ok"] is True else ("no" if c["ok"] is False else "n/a")
            detail = "" if c["ok"] is True else f" ({c['detail']})"
            out.append(f"| `{c['recorded']}` | {c['desc']} | {mark}{detail} |")
        out.append("")

    if errors:
        out.append("## Query errors\n")
        for backend, name, err in errors:
            out.append(f"- `{backend}` `{name}`: {err}")
        out.append("")

    out.append("## Summary\n")
    for b in backends:
        ok = sum(1 for r in rows if r["backends"].get(b, {}).get("ok"))
        out.append(f"- `{b}` PromQL support: {ok}/{len(rows)}")

    card = [m for m in mismatches if m["kind"] == "cardinality"]
    vhash = [m for m in mismatches if m["kind"] == "value_hash"]
    other = [m for m in mismatches if m["kind"] not in ("cardinality", "value_hash")]
    metricsql = [
        m
        for m in vhash
        if is_metricsql_backend(m["backend"]) and m["label"].startswith("MetricsQL")
    ]
    unexpected_hash = [m for m in vhash if m not in metricsql]

    out.append(f"- fingerprint mismatches vs `{ref_name}`: {len(mismatches)}")
    out.append(f"  - cardinality / point-count: {len(card)}")
    out.append(f"  - value-hash (unexpected): {len(unexpected_hash)}")
    out.append(f"  - MetricsQL semantic (VictoriaMetrics): {len(metricsql)}")
    if other:
        out.append(f"  - other: {len(other)}")
    if mismatches:
        out.append("\n### Mismatch detail\n")
        for m in mismatches:
            out.append(
                f"- `{m['backend']}` `{m['query']}`: {m['label']} (`{m['reason']}`)"
            )
    out.append("")
    return "\n".join(out)


def render_dashboard(results, rows, board, root, series_matched=None):
    """Client payload for one size. Scores and systems are for this size only."""
    series_matched = series_matched or {}
    backends = [b for b, _, _ in results]
    path_by_backend = {b: path for b, path, _ in results}
    queries = []
    for r in rows:
        systems = {}
        for b in backends:
            info = r["backends"].get(b) or {}
            systems[b] = {
                "ok": bool(info.get("ok")),
                "error": info.get("error"),
                "cold_s": info.get("cold_s"),
                "warm_s": info.get("warm_s"),
                "match": info.get("match"),
            }
        queries.append(
            {
                "name": r["name"],
                "horizon": r.get("horizon"),
                "type": r.get("type"),
                "source": r.get("source"),
                "series_matched": series_matched.get(r["name"]),
                "systems": systems,
            }
        )
    systems = []
    for s in board.get("systems") or []:
        entry = dict(s)
        path = path_by_backend.get(s.get("entry") or s["backend"])
        if path:
            entry["result"] = os.path.relpath(path, root)
        systems.append(entry)
    return {
        "size": board.get("size"),
        "scale": board.get("scale"),
        "step": board.get("step"),
        "machine": board.get("machine"),
        "machines": board.get("machines") or [],
        "days": board.get("days"),
        "total_samples": board.get("total_samples"),
        "reference": board.get("reference"),
        "scoring": board.get("scoring"),
        "horizons": board.get("horizons") or [],
        "queries_by_horizon": board.get("queries_by_horizon") or {},
        "common_ok_queries": board.get("common_ok_queries") or [],
        "systems": systems,
        "queries": queries,
    }


def _size_sort_key(size):
    upper = str(size).upper()
    if upper in SIZE_ORDER:
        return (0, SIZE_ORDER.index(upper))
    try:
        return (1, int(size))
    except (TypeError, ValueError):
        return (2, str(size))


def catalog_entry_from_board(size, board, has_dashboard):
    profile = PROFILES.get(str(size).upper()) or {}
    systems = []
    for s in board.get("systems") or []:
        name = s.get("backend")
        if name and name not in systems:
            systems.append(name)
    machines = []
    for label in (board.get("machines") or []) + [board.get("machine")]:
        if label and label not in machines:
            machines.append(label)
    instance_type = None
    try:
        cfg = load_size_config(size)
        instance_type = cfg.get("instance_type")
        if not board.get("machine"):
            board = dict(board)
            board["machine"] = cfg.get("machine")
        elif board["machine"] != cfg.get("machine"):
            instance_type = instance_type_from_machine(board["machine"])
    except ValueError:
        pass
    return {
        "size": board.get("size") or size,
        "scale": board.get("scale") if board.get("scale") is not None else profile.get("scale"),
        "step": board.get("step")
        or default_step_for_size(size)
        or profile.get("step"),
        "machine": board.get("machine"),
        "machines": machines or ([board.get("machine")] if board.get("machine") else []),
        "instance_type": instance_type,
        "days": board.get("days"),
        "total_samples": board.get("total_samples"),
        "systems": systems,
        "dashboard": f"{size}/dashboard.json",
        "published": bool(has_dashboard),
    }


def discover_published_sizes(results_dir):
    """Return catalog entries for sizes that have dashboard.json."""
    entries = []
    if not results_dir or not os.path.isdir(results_dir):
        return entries
    for path in glob.glob(os.path.join(results_dir, "*", "dashboard.json")):
        size = os.path.basename(os.path.dirname(path))
        with open(path) as f:
            dash = json.load(f)
        board = {
            "size": dash.get("size") or size,
            "scale": dash.get("scale"),
            "step": dash.get("step"),
            "machine": dash.get("machine"),
            "machines": dash.get("machines") or [],
            "days": dash.get("days"),
            "total_samples": dash.get("total_samples"),
            "systems": dash.get("systems") or [],
        }
        entries.append(catalog_entry_from_board(size, board, True))
    entries.sort(key=lambda e: _size_sort_key(e.get("size")))
    return entries


def render_sizes_index_md(catalog):
    out = []
    out.append("# ClickBench timeseries boards\n")
    out.append(
        "Results are grouped by size profile. Each size is a fixed workload "
        "profile (cardinality scale and scrape step) run on a fixed instance "
        "type, so entries are only comparable within a size.\n"
    )
    out.append("Open [index.html](index.html) for the interactive board.\n")
    out.append("| size | scale | step | machine | samples | systems | board |")
    out.append("|---|--:|--:|---|--:|--:|---|")
    for e in catalog:
        step = e.get("step")
        step_s = f"{step}s" if step is not None else "n/a"
        samples = fmt_int(e.get("total_samples"))
        n_sys = len(e.get("systems") or [])
        size = e.get("size")
        out.append(
            f"| {size} | {e.get('scale')} | {step_s} | `{board_machine_label(e)}` | "
            f"{samples} | {n_sys} | `{size}/dashboard.json` |"
        )
    out.append("")
    out.append("L is the default size when a board for it exists.\n")
    out.append("Per-size dashboard payloads live under `<size>/dashboard.json`.\n")
    out.append("")
    out.append(
        "Per-system raw runs live under "
        "`<system>/results/<size>/<YYYYMMDD>/<machine>.json`.\n"
    )
    return "\n".join(out)


def write_sizes_catalog(results_dir):
    catalog = discover_published_sizes(results_dir)
    payload = {"default": "L", "sizes": catalog}
    json_path = os.path.join(results_dir, "sizes.json")
    md_path = os.path.join(results_dir, "index.md")
    with open(json_path, "w") as f:
        json.dump(payload, f, indent=2, sort_keys=True)
        f.write("\n")
    with open(md_path, "w") as f:
        f.write(render_sizes_index_md(catalog))
    return json_path, md_path, catalog


def render_size_redirect(size):
    dest = f"../index.html#size={html.escape(str(size), quote=True)}"
    # Match the board while the browser waits for the redirect target.
    return (
        "<!doctype html><html class='dark'><head><meta charset='utf-8'>"
        f"<meta http-equiv='refresh' content='0;url={dest}'>"
        "<style>.dark { color-scheme: dark; background: #04293a; }</style>"
        "<script>try { if (localStorage.getItem('clockbench-theme') === 'light') "
        "document.documentElement.classList.remove('dark'); } catch {}</script>"
        f"<title>ClickBench timeseries ({html.escape(str(size))})</title>"
        f"</head><body><p>Open the <a href='{dest}'>results board</a> "
        f"for size {html.escape(str(size))}.</p></body></html>\n"
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", required=True, help="repo root containing <system>/results/<size>/<date>/ trees")
    ap.add_argument("--out-dir", required=True, help="directory for the aggregate artifacts")
    ap.add_argument("--date", default=None, help="pin one YYYYMMDD result date (default: newest per system)")
    ap.add_argument("--machine", default=os.environ.get("BENCH_MACHINE"))
    ap.add_argument(
        "--size",
        default=os.environ.get("BENCH_SIZE_PATH") or os.environ.get("BENCH_SIZE"),
        help="size profile name or path key (default: from BENCH_SIZE / BENCH_SCALE)",
    )
    ap.add_argument(
        "--systems",
        default=os.environ.get("BENCH_SYSTEMS", ""),
        help="comma-separated systems to include (default: discover all)",
    )
    ap.add_argument("--eps", type=float, default=1e-6)
    ap.add_argument("--eps-rel", type=float, default=1e-9)
    ap.add_argument("--strict", action="store_true")
    args = ap.parse_args()

    machine = args.machine or "local"
    if args.size:
        size = args.size
    else:
        _letter, _n, size = resolve_size_env()
    # Accept comma- and/or whitespace-separated lists (run.sh passes spaces).
    systems = [s for s in args.systems.replace(",", " ").split() if s] or None
    results = discover_results(args.root, machine, size, systems, args.date)
    if not results:
        print(
            f"ERROR: no */results/{size}/*/{machine}.json found under {args.root}"
            + (f" for date {args.date}" if args.date else ""),
            file=sys.stderr,
        )
        sys.exit(2)

    rows, errors, mismatches, cross, ref_name = build_matrix(results, args.eps, args.eps_rel)
    board = render_leaderboard(results, rows, ref_name)
    board["size"] = size
    if not board.get("step"):
        board["step"] = default_step_for_size(board.get("size") or size)
    dashboard = render_dashboard(results, rows, board, args.root)

    os.makedirs(args.out_dir, exist_ok=True)
    dash_path = os.path.join(args.out_dir, "dashboard.json")
    html_path = os.path.join(args.out_dir, "index.html")
    with open(dash_path, "w") as f:
        json.dump(dashboard, f, indent=2, sort_keys=True)
        f.write("\n")
    with open(html_path, "w") as f:
        f.write(render_size_redirect(board.get("size") or size))

    print(
        f"wrote {dash_path}\nwrote {html_path}",
        file=sys.stderr,
    )

    cross_failed = [c for c in cross if c["ok"] is False]
    # MetricsQL same-shape hash diffs are expected for VictoriaMetrics, not
    # a load/query failure. Strict mode still fails on cardinality / unexpected
    # value-hash mismatches and query errors.
    strict_mismatches = [
        m
        for m in mismatches
        if not (
            is_metricsql_backend(m["backend"])
            and m["kind"] == "value_hash"
            and m["label"].startswith("MetricsQL")
        )
    ]
    if args.strict and (strict_mismatches or errors or cross_failed):
        print(
            f"\nSTRICT: {len(strict_mismatches)} mismatch(es), {len(errors)} error(s), "
            f"{len(cross_failed)} cross-check failure(s) "
            f"({len(mismatches) - len(strict_mismatches)} MetricsQL diffs ignored)",
            file=sys.stderr,
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
