"""The data of the whitepaper: a group of the randomized benchmark, as
collect-results.py stores it (random/results/YYYYMMDD/<group>.json), and
every number, table and chart series computed from it.

Nothing here is written by a language model. The metrics are the ones of
lib/metrics.py (the geomean of the relative times, failures counting as 5
times the slowest correct run), computed with its functions.

  load(path)       the group file
  build(group)     the model: a dict, see build()
"""

import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
RANDOM_DIR = os.path.dirname(HERE)
CLICKBENCH_DIR = os.path.dirname(RANDOM_DIR)
sys.path.insert(0, os.path.join(RANDOM_DIR, "lib"))
sys.path.insert(0, CLICKBENCH_DIR)
sys.path.insert(0, HERE)
import check  # noqa: E402
import metrics  # noqa: E402
import result_checks  # noqa: E402

REPOSITORY = "https://github.com/ClickHouse/ClickBench"
FAILED = metrics.FAILED
STATUSES = ("ok", "wrong", "error", "timeout", "unsupported", "unverified")

# The machine types the benchmark usually runs on (AWS EC2); other types are
# shown by their name only.
MACHINES = {
    "c6a.large": "2 vCPU, 4 GiB of memory, AMD EPYC 7R13",
    "c6a.xlarge": "4 vCPU, 8 GiB of memory, AMD EPYC 7R13",
    "c6a.2xlarge": "8 vCPU, 16 GiB of memory, AMD EPYC 7R13",
    "c6a.4xlarge": "16 vCPU, 32 GiB of memory, AMD EPYC 7R13",
    "c6a.metal": "192 vCPU, 384 GiB of memory, AMD EPYC 7R13",
    "c7a.metal-48xl": "192 vCPU, 384 GiB of memory, AMD EPYC 9R14",
    "c8g.4xlarge": "16 vCPU, 32 GiB of memory, AWS Graviton4",
    "c8g.metal-48xl": "192 vCPU, 384 GiB of memory, AWS Graviton4",
    "t3a.small": "2 vCPU, 2 GiB of memory, AMD EPYC 7571",
}

FEATURES = {
    "join": "Joins",
    "in_subquery": "IN subqueries",
    "exists": "EXISTS",
    "scalar_subquery": "Scalar subqueries",
    "correlated_subquery": "Correlated subqueries",
    "window": "Window functions",
    "cte": "Common table expressions",
    "derived_table": "Subqueries in FROM",
    "group_by_having": "GROUP BY with HAVING",
    "case": "CASE expressions",
    "set_operation": "Set operations",
    "count_distinct": "COUNT(DISTINCT)",
    "string_functions": "String functions and LIKE",
    "date_time": "Date and time arithmetic",
    "multi_level": "Nested aggregation",
    "top_n_per_group": "Top-N per group",
}


def load(path):
    """The group file, checked: only what check.py knows, in the form it
    knows, reaches the documents. Raises check.Invalid (a ValueError)."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    try:
        return check.conform(result_checks.loads_strict(text))
    except (RecursionError, ArithmeticError) as e:
        # A file nested too deep, a number too large for a float: not a group file either.
        raise check.Invalid(f"{type(e).__name__}: {e}") from e


def seconds(t):
    """A time for a table: three significant digits."""
    if t is None:
        return "–"
    if t < 0.9995:
        return f"{t:.3f}"
    if t < 9.995:
        return f"{t:.2f}"
    if t < 99.95:
        return f"{t:.1f}"
    return f"{t:,.0f}"


def ratio(x):
    if x is None:
        return "–"
    return f"{x:.2f}" if x < 99.995 else f"{x:,.0f}"


def size(n):
    """A data size, decimal units as in report.py."""
    if not isinstance(n, (int, float)):
        return "–"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1000:
            return f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.1f} PB"


def count(n):
    return f"{n:,}"


def rows_in_words(n):
    for scale, word in ((10 ** 9, "billion"), (10 ** 6, "million"), (10 ** 3, "thousand")):
        if n >= scale:
            x = n / scale
            return (f"{x:.0f}" if x == int(x) else f"{x:.1f}") + " " + word
    return str(n)


def duration(t):
    """A long time in words: 1 h 12 min."""
    if t is None:
        return "–"
    t = int(round(t))
    if t < 120:
        return f"{t} s"
    if t < 7200:
        return f"{t // 60} min {t % 60} s" if t % 60 and t < 600 else f"{round(t / 60)} min"
    return f"{t // 3600} h {round(t % 3600 / 60)} min"


def join_names(names):
    """A list in words: "A", "A and B", "A, B, and C"."""
    names = list(names)
    if len(names) <= 2:
        return " and ".join(names)
    return ", ".join(names[:-1]) + ", and " + names[-1]


def short_name(name):
    """The name of a system without its qualifier: ClickHouse (Iceberg) is ClickHouse."""
    return name.split(" (")[0].strip() or name


def brief_names(names):
    """{name: the name without a qualifier that all the names share}, for
    the places with little room: when every system is on Iceberg, the title
    says so, and a small chart can say ClickHouse for ClickHouse (Iceberg).
    Names that have different qualifiers, or none, stay as they are."""
    names = list(names)
    tails = {name[len(short_name(name)):] for name in names}
    shared = len(names) > 1 and len(tails) == 1 and tails != {""}
    return {name: short_name(name) if shared else name for name in names}


def kind_tags(name, tags):
    """The tags of a system without the one that repeats its name: the
    entries of ClickHouse have the tag "ClickHouse derivative", which says
    nothing about ClickHouse."""
    own = short_name(name).lower() + " derivative"
    return [t for t in tags if t.lower() != own]


def baseline_note(verdicts, names):
    """What the gaps of the category requirements are measured to."""
    baselines = {v.get("baseline") for v in verdicts if v.get("widening") is not None}
    if not baselines:
        return "The gaps to ClickHouse are not measured in this group."
    if len(baselines) == 1 and None not in baselines:
        return f"The gaps are to {names.get(*baselines, 'ClickHouse')}."
    return "The gaps are to ClickHouse."


def system_name(directory):
    """The name of a system without a result, from its template in the repository."""
    try:
        with open(os.path.join(CLICKBENCH_DIR, directory, "template.json")) as f:
            name = json.load(f).get("system")
    except (OSError, ValueError, AttributeError):
        return directory
    return name if result_checks.is_plain_text(name, 100) and name.strip() else directory


def signature(detail):
    """An error text reduced to what repeats between the queries."""
    line = next((l.strip() for l in (detail or "").splitlines() if l.strip()), "")
    line = re.sub(r"\x1B\[[0-9;]*m", "", line)
    return re.sub(r"\d+", "N", line)[:160]


def cells_of(system, penalties, queries):
    """For every query: what the system did on it."""
    by_query = {}
    for run in system["runs"]:
        by_query.setdefault(run["id"], []).append(run)
    scores = metrics.average_times({"executions": system["runs"]}, penalties)
    cells = {}
    for q in queries:
        runs = sorted(by_query.get(q["id"], []), key=lambda r: r["repeat"])
        ok = [r["time"] for r in runs if r["status"] not in FAILED]
        failed = [r for r in runs if r["status"] in FAILED]
        cells[q["id"]] = {
            "runs": runs,
            "statuses": [r["status"] for r in runs],
            "average": sum(ok) / len(ok) if ok else None,
            "fastest": min(ok) if ok else None,
            "slowest": max(ok) if ok else None,
            "ok": len(ok), "failed": len(failed),
            # The time that counts for the geomean: failures as the penalty.
            "score": scores.get(q["id"]),
            "detail": next((r.get("detail") for r in failed if r.get("detail")), None),
            "output": next((r.get("output") for r in failed if r.get("output")), None),
            "outcome": "none" if not runs else "ok" if not failed else "failed" if not ok else "partial",
        }
    return cells


def geomean(values):
    values = [v for v in values if v is not None]
    return math.exp(sum(math.log(v) for v in values) / len(values)) if values else None


def machine_model(group, machine):
    queries = group["queries"]
    systems = [s for s in group["systems"] if s["machine"] == machine]
    results = [{"directory": s["directory"], "executions": s["runs"]} for s in systems]
    penalties = metrics.failure_times(results)
    geomeans = metrics.geomeans(results)

    out = []
    for s in systems:
        counts = {status: s["counts"].get(status, 0) for status in STATUSES}
        total = sum(s["counts"].values())
        out.append({
            "directory": s["directory"], "name": s.get("system") or s["directory"],
            "tags": kind_tags(s.get("system") or s["directory"], s.get("tags") or []), "proprietary": s.get("proprietary") == "yes", "tuned": s.get("tuned") == "yes",
            "commit": s.get("commit"),
            "translator": s.get("translator"),
            "load_time": s.get("load_time"), "data_size": s.get("data_size"),
            "total_time": s["total_time"],
            "geomean": geomeans.get(s["directory"]),
            "counts": counts, "executions": total, "failures": sum(counts[x] for x in FAILED),
            "restarts": s.get("restarts", 0),
            "reference": s.get("reference", {}),
            "cells": cells_of(s, penalties, queries),
        })
    # A system whose every run failed has no place in the ranking: last.
    out.sort(key=lambda s: (not (s["counts"]["ok"] or s["counts"]["unverified"]), s["geomean"] is None, s["geomean"] or 0))
    for rank, s in enumerate(out, 1):
        s["rank"] = rank
        s["dead"] = not (s["counts"]["ok"] or s["counts"]["unverified"])

    # Per query: the best time, and every system's ratio to it.
    per_query = {}
    for q in queries:
        scores = {s["directory"]: s["cells"][q["id"]]["score"] for s in out if s["cells"][q["id"]]["score"] is not None}
        usable = q["id"] in penalties and bool(scores)
        best = min(scores.values()) if usable else None
        winner = min(scores, key=scores.get) if usable else None
        ratios = {}
        for s in out:
            cell = s["cells"][q["id"]]
            cell["ratio"] = ((metrics.CONSTANT_TIME_ADD + cell["score"]) / (metrics.CONSTANT_TIME_ADD + best)
                             if usable and cell["score"] is not None else None)
            ratios[s["directory"]] = cell["ratio"]
        spread = [r for d, r in ratios.items() if r is not None]
        per_query[q["id"]] = {"usable": usable, "best": best, "winner": winner,
                              "spread": max(spread) if spread else None,
                              "failures": sum(1 for s in out if s["cells"][q["id"]]["failed"])}
    for s in out:
        s["wins"] = sum(1 for q in queries if per_query[q["id"]]["winner"] == s["directory"])

    # The share of the queries a system answers correctly within a factor of
    # the best time (a performance profile); a query without a correct run of
    # the system is never within any factor.
    usable = [q["id"] for q in queries if per_query[q["id"]]["usable"]]
    for s in out:
        s["profile"] = sorted(s["cells"][q]["ratio"] for q in usable
                              if s["cells"][q]["ok"] and s["cells"][q]["ratio"] is not None)
        s["within"] = {factor: (sum(1 for r in s["profile"] if r <= factor) / len(usable) if usable else None)
                       for factor in (1.5, 2, 5, 10)}

    # The geomean of the ratios over the queries with a feature.
    features = []
    for feature, title in FEATURES.items():
        ids = [q["id"] for q in queries if feature in (q.get("features") or []) and per_query[q["id"]]["usable"]]
        if len(ids) < 3:
            continue
        features.append({"feature": feature, "title": title, "queries": len(ids),
                         "geomeans": {s["directory"]: geomean([s["cells"][q]["ratio"] for q in ids]) for s in out}})

    # Failures of a system by kind and message.
    for s in out:
        kinds = {}
        for q in queries:
            for run in s["cells"][q["id"]]["runs"]:
                if run["status"] in FAILED:
                    key = (run["status"], signature(run.get("detail")))
                    entry = kinds.setdefault(key, {"status": run["status"], "signature": key[1], "runs": 0,
                                                   "queries": [], "detail": (run.get("detail") or "").strip()})
                    entry["runs"] += 1
                    if q["id"] not in entry["queries"]:
                        entry["queries"].append(q["id"])
        s["failure_kinds"] = sorted(kinds.values(), key=lambda k: -k["runs"])

    # Every pair of systems: on how many queries each is faster, and the
    # geomean of the time ratios (the first over the second).
    pairs = []
    for i, a in enumerate(out):
        for b in out[i + 1:]:
            both = [q for q in usable if a["cells"][q]["score"] is not None and b["cells"][q]["score"] is not None]
            if not both:
                continue
            logs = [math.log((metrics.CONSTANT_TIME_ADD + a["cells"][q]["score"]) /
                             (metrics.CONSTANT_TIME_ADD + b["cells"][q]["score"])) for q in both]
            pairs.append({"a": a["directory"], "b": b["directory"], "queries": len(both),
                          "a_faster": sum(1 for x in logs if x < 0), "b_faster": sum(1 for x in logs if x > 0),
                          "ratio": math.exp(sum(logs) / len(logs))})

    missing = [{"directory": m["directory"], "name": system_name(m["directory"]), "error": m.get("error") or "the run failed",
                "pending": bool(m.get("pending"))}
               for m in group.get("missing", []) if m.get("machine") in (machine, None)]
    verdicts = [v for v in group.get("production", []) if v.get("machine") == machine]
    return {"machine": machine, "description": MACHINES.get(machine), "systems": out, "missing": missing,
            "queries": per_query, "usable": len(usable), "features": features, "pairs": pairs, "production": verdicts}


def build(group):
    """The model of a group:

      group, date, rows, repeats, parallel, query_timeout, seed, clickhouse_version
      generation    how the queries were made: model, generated, valid, rejected
      queries       [{id, sql, features, description}]
      machines      [machine_model], by the machine type
      names         {directory: name of the system}
      title         the systems and the machines, in words
      commit        the commit of ClickBench the machines ran (the most common one)
    """
    machines = sorted({s["machine"] for s in group["systems"]} |
                      {m["machine"] for m in group.get("missing", []) if m.get("machine")})
    models = [machine_model(group, m) for m in machines]
    names = {}
    for m in models:
        for s in m["systems"] + m["missing"]:
            names.setdefault(s["directory"], s["name"])
    commits = [s.get("commit") for s in group["systems"] if s.get("commit")]
    features = {}
    for q in group["queries"]:
        for f in q.get("features") or []:
            features[f] = features.get(f, 0) + 1
    # The order of the first machine's ranking, then the systems without a result.
    order = []
    for m in models:
        for s in m["systems"] + m["missing"]:
            if s["directory"] not in order:
                order.append(s["directory"])
    return {
        "group": group["group"], "date": group.get("date"), "launched": group.get("launched"),
        "rows": group.get("rows"), "repeats": group.get("repeats"), "parallel": group.get("parallel"),
        "query_timeout": group.get("query_timeout"), "seed": group.get("seed"),
        "clickhouse_version": group.get("clickhouse_version"),
        "generation": group.get("generation") or {},
        "queries": group["queries"], "feature_counts": features,
        "machines": models, "names": names, "order": order,
        "title": f"{join_names(names[d] for d in order)} on {join_names(machines)}",
        "commit": max(set(commits), key=commits.count) if commits else None,
        "results_path": f"random/results/{(group.get('date') or '').replace('-', '')}/{group['group']}.json",
        "launch_url": launch_url(group),
    }


def launch_url(group):
    """The run of the workflow that launched the group, if the file has it:
    a run of this repository, not of any other one."""
    url = group.get("launch_url")
    return url if isinstance(url, str) and re.fullmatch(re.escape(REPOSITORY) + r"/actions/runs/[0-9]{1,20}", url) else None


def fingerprint(group):
    """What identifies the measurements of a group: a whitepaper is made again
    when this changes, and not when only the comparison with the main
    benchmark does (the "production" section moves with the daily results)."""
    import hashlib
    systems = [[s["directory"], s["machine"], s.get("commit"), s["total_time"], s.get("load_time"), s.get("data_size"),
                sorted((r["id"], r["repeat"], r["status"], r["time"]) for r in s["runs"])]
               for s in group["systems"]]
    missing = sorted((m["directory"], m.get("machine") or "", m.get("error") or "") for m in group.get("missing", []))
    text = json.dumps([group["group"], sorted(systems, key=lambda s: s[:2]), missing], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:12]
