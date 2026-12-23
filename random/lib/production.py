"""The requirements of the "Production" and "Challenger" categories that the randomized benchmark checks.

From the README of ClickBench, a Production system:
  - "changing benchmark queries does not lead to crashes or deadlocks";
  - "changing benchmark queries does not widen the performance gap to the
    baseline by more than two times compared to ClickHouse".

The randomized benchmark changes the queries (and the data), so it checks both
for every system of a group, on every machine type:

Crashes and deadlocks: the system went down during the run (the driver
restarted it), an execution failed with a lost connection or a crash of the
server, or an execution ran into the query timeout (a hang, or a query slower
than the timeout, which is as bad for a user). A system of the group without
a result (it failed to install, load, or run) fails too: there is nothing to
qualify it with.

The gap: on the randomized queries, the geometric mean over the queries of
(0.01 + average time of the system) / (0.01 + average time of ClickHouse), with
the failures counting as in lib/metrics.py; on the standard queries, the same
ratio of the hot times (the best of the second and third runs) of the latest
results of the system and of ClickHouse in the main benchmark on the same
machine type (queries without a result on either side are skipped). The gap
widens by random gap / standard gap; more than 2 fails.

A Challenger system: "changing benchmark queries or data does not lead to
crashes and does not widen the performance gap to the baseline by more than ten
times compared to ClickHouse": the same, but timeouts don't count, and the gap may
widen up to 10 times.

The level of a system is the highest category whose requirements it passes here:
production, challenger or enthusiast. A system in a higher category (Elite counts
as Production) is marked for demotion.

The baseline is the "clickhouse" entry of the group. A group without it is
compared with its only other entry of ClickHouse, if it has exactly one: a
group of Iceberg entries with "clickhouse-iceberg". The standard gap of a
directory is taken from the directory of the same name and from the directory
of the baseline in the main benchmark.

Without a gap to compare (no baseline in the group, no result of the baseline,
no result in the main benchmark on the machine type) the widening is not
measured, and that is not a failure: a system that did not crash has no level
then (None), and is not marked for demotion.
"""

import glob
import json
import math
import os
import re

import metrics

CLICKBENCH_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BASELINE = "clickhouse"
MAX_WIDENING = 2.0
# The Challenger requirement: "changing benchmark queries or data does not lead to
# crashes and does not widen the performance gap to the baseline by more than ten
# times compared to ClickHouse" (timeouts are not crashes).
CHALLENGER_MAX_WIDENING = 10.0
LEVELS = ("enthusiast", "challenger", "production")

# Errors that mean the server is gone, not that it refused the query.
CRASH = re.compile(r"connection (?:refused|reset|closed|lost|aborted)|server closed the connection|"
                   r"broken pipe|segmentation fault|sigsegv|core dumped|terminated abnormally|"
                   r"terminating connection|unexpected eof|end of file|no route to host|"
                   r"could not connect|failed to connect|cannot connect|can't connect|couldn't connect|"
                   r"connection to server on socket|the database system is|http 000|empty reply from server|"
                   r"remotedisconnected|connectionerror|killed", re.IGNORECASE)


def category(directory):
    try:
        with open(os.path.join(CLICKBENCH_DIR, directory, "template.json")) as f:
            return json.load(f).get("category")
    except (OSError, ValueError):
        return None


def main_result(directory, machine):
    """The latest untuned result of the directory on the machine type in the main benchmark."""
    best = None
    for path in glob.glob(os.path.join(CLICKBENCH_DIR, directory, "results", "*", "*.json")):
        try:
            with open(path) as f:
                r = json.load(f)
        except (OSError, ValueError):
            continue
        if r.get("machine") != machine or r.get("tuned") == "yes" or not isinstance(r.get("result"), list):
            continue
        if best is None or r.get("date", "") > best.get("date", ""):
            best = r
    return best


def hot(runs):
    tries = [t for t in runs[1:] if isinstance(t, (int, float))]
    return min(tries) if tries else None


def baseline(directories):
    """The entry of ClickHouse that the gaps of a group are measured to, or None."""
    directories = set(directories)
    if BASELINE in directories:
        return BASELINE
    others = sorted(d for d in directories if d.startswith(BASELINE + "-"))
    return others[0] if len(others) == 1 else None


def standard_gap(directory, machine, base=BASELINE):
    """(gap, date of the system's result, date of ClickHouse's) or None."""
    system, baseline = main_result(directory, machine), main_result(base, machine)
    if system is None or baseline is None:
        return None
    logs = []
    for a, b in zip(system["result"], baseline["result"]):
        a, b = hot(a), hot(b)
        if a is not None and b is not None:
            logs.append(math.log((metrics.CONSTANT_TIME_ADD + a) / (metrics.CONSTANT_TIME_ADD + b)))
    if not logs:
        return None
    return math.exp(sum(logs) / len(logs)), system.get("date"), baseline.get("date")


def random_gaps(results, base=BASELINE):
    """{directory: gap to the baseline} for the results of one machine type."""
    penalties = metrics.failure_times(results)
    averages = {r["directory"]: metrics.average_times(r, penalties) for r in results}
    base = averages.get(base)
    if base is None:
        return {}
    out = {}
    for d, a in averages.items():
        logs = [math.log((metrics.CONSTANT_TIME_ADD + a[q]) / (metrics.CONSTANT_TIME_ADD + base[q]))
                for q in sorted(penalties) if q in a and q in base]
        out[d] = math.exp(sum(logs) / len(logs)) if logs else None
    return out


def crashes(result):
    """(restarts, executions failed with a crash or a lost connection, timeouts)."""
    crashed = sum(1 for e in result["executions"]
                  if e["status"] == "error" and CRASH.search(e.get("detail") or e.get("error") or ""))
    return result.get("restarts", 0), crashed, result["counts"].get("timeout", 0)


def check(results, machine, missing=()):
    """The verdict for every system of one machine type: a list of dicts,
    in the order of the results, then the missing systems."""
    missing = [m for m in missing if m.get("machine") in (None, machine)]
    directories = [r["directory"] for r in results] + [m["directory"] for m in missing]
    base = baseline(directories)
    several = any(d.startswith(BASELINE + "-") for d in directories)
    gaps = random_gaps(results, base)
    out = []
    for r in results:
        d = r["directory"]
        restarts, crashed, timeouts = crashes(r)
        reasons = []
        if restarts:
            reasons.append(f"went down {restarts} times")
        if crashed:
            reasons.append(f"{crashed} executions lost the server")
        # What fails the Challenger requirement too: the crashes.
        challenger = list(reasons)
        if timeouts:
            reasons.append(f"{timeouts} executions hit the timeout of {r['query_timeout']} s")
        gap = gaps.get(d)
        standard = None if base is None else (1.0, None, None) if d == base else standard_gap(d, machine, base)
        widening = gap / standard[0] if gap is not None and standard is not None else None
        unmeasured = None
        if widening is None:
            unmeasured = "no gap to compare: " + (
                "no entry of ClickHouse in the group" if base is None and not several else
                f"several entries of ClickHouse in the group and no {BASELINE} among them" if base is None else
                f"{base} has no result in the group" if gap is None else
                f"no result of {d} or of {base} in the main benchmark on {machine}")
        else:
            if widening > MAX_WIDENING:
                reasons.append(f"the gap to ClickHouse widens {widening:.1f} times")
            if widening > CHALLENGER_MAX_WIDENING:
                challenger.append(f"the gap to ClickHouse widens {widening:.1f} times")
        # A widening that is not measured is not a failed requirement: a
        # system that did not crash has no level then.
        level = "enthusiast" if challenger else None if unmeasured else "challenger" if reasons else "production"
        if unmeasured:
            reasons.append(unmeasured)
            challenger.append(unmeasured)
        out.append({"directory": d, "category": category(d), "baseline": base, "restarts": restarts, "crashed": crashed,
                    "timeouts": timeouts, "random_gap": gap, "standard_gap": standard[0] if standard else None,
                    "standard_date": standard[1] if standard else None, "widening": widening,
                    "passes": not reasons, "reasons": reasons,
                    "challenger_passes": not challenger, "challenger_reasons": challenger, "level": level})
    for m in missing:
        out.append({"directory": m["directory"], "category": category(m["directory"]), "baseline": base, "restarts": None,
                    "crashed": None, "timeouts": None, "random_gap": None, "standard_gap": None,
                    "standard_date": None, "widening": None, "passes": False,
                    "reasons": ["no result: " + (m.get("error") or "the run failed")],
                    "challenger_passes": False, "challenger_reasons": ["no result"], "level": "enthusiast"})
    return out


def demote(verdict):
    """Whether the verdict means the system must leave its category: a Production
    or Elite system that fails the Production requirements, or a Challenger that
    fails the Challenger requirement. A system without a level (its widening
    is not measured) stays where it is."""
    category = "production" if verdict["category"] == "elite" else verdict["category"]
    return (verdict["level"] is not None and category in LEVELS
            and LEVELS.index(category) > LEVELS.index(verdict["level"]))
