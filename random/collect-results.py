#!/usr/bin/env python3
"""Writes the results of the groups of the randomized benchmark into the
repository: random/results/YYYYMMDD/<group>.json, one file per group (several
groups can run on a day), YYYYMMDD being the day the group was launched.

Usage: collect-results.py [--since-hours 24] [--group <id> ...] [--sink URL]

Takes every group with a result or a log of a machine in the sink in the last
--since-hours hours (or the given groups) and writes its whole file again
from the sink: the results of a group arrive over hours, one machine after
another. A file holds:

  - the parameters of the group (rows, repeats, workers, timeout, seed, the
    ClickHouse version of the data and the reference, the model of the
    queries and the statistics of their generation, the machine types, the
    run of the launcher),
  - the queries: SQL, the adaptation for ClickHouse that the reference runs,
    features, description,
  - for every system and machine: the translations of the queries, the load
    time, the data size, the total and penalized time, the geomean (see
    lib/metrics.py), the counts, the reference times, and every run of every
    query (status, start, time, the time reported by the system, the error;
    for a wrong result, the beginning of the output),
  - the systems of the group without a result on a machine type, with the
    error from the log of their machine, or "pending": true while the
    machine has sent neither a result nor a log; and their translations.
    A group is finished when nothing is pending (whitepaper/build.py waits
    for that).

Prints the paths of the files it wrote.
"""

import argparse
import base64
import gzip
import json
import os
import re
import sys
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "lib"))
import attempts  # noqa: E402
import metrics  # noqa: E402
import production  # noqa: E402
import revalidate  # noqa: E402

# Used with fullmatch: "$" would accept a line break at the end.
GROUP_RE = re.compile(r"[0-9a-f-]{36}")
MACHINE_RE = re.compile(r"[a-z0-9][a-z0-9.-]{1,30}")
LAUNCH_RE = re.compile(r"https://github\.com/[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}/actions/runs/[0-9]{1,20}")


def query(sink, sql):
    with urllib.request.urlopen(sink + "&query=" + urllib.parse.quote(sql), timeout=300) as response:
        return response.read().decode()


def rows(sink, sql):
    return [json.loads(line) for line in query(sink, sql + " FORMAT JSONEachRow").splitlines() if line]


def recent_groups(sink, since_hours):
    """The groups with a result or a log of a machine in the last hours: the
    log of a machine that failed can be the last thing a group sends."""
    return [r["g"] for r in rows(sink, f"""
        SELECT DISTINCT if(startsWith(content, 'Randomized benchmark group: '),
                           extract(content, '^Randomized benchmark group: ([0-9a-f-]+), system: '),
                           JSONExtractString(content, 'group')) AS g
        FROM sink.data
        WHERE time >= now() - INTERVAL {int(since_hours)} HOUR
          AND (JSONExtractString(content, 'kind') = 'random-benchmark'
               OR startsWith(content, 'Randomized benchmark group: '))""") if GROUP_RE.fullmatch(r["g"])]


last_error = attempts.last_error


def collect(sink, group):
    if not GROUP_RE.fullmatch(group):
        raise ValueError("not the id of a group")
    payload_rows = rows(sink, f"""
        SELECT content, toString(time) AS t FROM sink.data
        WHERE time >= now() - INTERVAL 60 DAY
          AND JSONExtractString(content, 'kind') = 'random-benchmark-payload'
          AND JSONExtractString(content, 'group') = '{group}'
        ORDER BY time""")
    payloads, launched, expected, launch_url = {}, None, [], None
    for row in payload_rows:
        p = json.loads(row["content"])
        # The earliest payload of a system: the launcher stores it before the machines start.
        if p.get("system") in payloads:
            continue
        try:
            payloads[p["system"]] = json.loads(gzip.decompress(base64.b64decode(p["data"])))
        except (ValueError, OSError, KeyError):
            continue
        if launched is None:
            # The machine types of the group and the run of the launcher, if
            # the launcher stored them: from the first row of the group only,
            # which is in the sink before anyone can know the id of the group.
            if isinstance(p.get("machines"), list):
                expected = sorted({m for m in p["machines"] if isinstance(m, str) and MACHINE_RE.fullmatch(m)})
            if isinstance(p.get("launch_url"), str) and LAUNCH_RE.fullmatch(p["launch_url"]):
                launch_url = p["launch_url"]
        launched = launched or row["t"]
    results = [(r["t"], json.loads(r["content"])) for r in rows(sink, f"""
        SELECT content, toString(time) AS t FROM sink.data
        WHERE time >= now() - INTERVAL 60 DAY
          AND JSONExtractString(content, 'kind') = 'random-benchmark'
          AND JSONExtractString(content, 'group') = '{group}'
        ORDER BY time""")]
    logs = rows(sink, f"""
        SELECT extract(content, 'system: ([a-z0-9_.-]+)') AS system,
               extract(content, 'Exit status: [0-9]+, instance type: ([a-z0-9.-]+),') AS machine,
               content, toString(time) AS t
        FROM sink.data
        WHERE time >= now() - INTERVAL 60 DAY
          AND startsWith(content, 'Randomized benchmark group: {group}, system: ')
        ORDER BY time""")
    # A group is what the launcher stored the queries of: a log alone, which
    # anyone can send, does not make one.
    if not results and not (logs and payloads):
        return None

    # The latest result of every (system, machine), unless a failed run came
    # after it (lib/attempts.py), validated again with the current validator
    # where the machine sent its outputs.
    latest, _ = attempts.latest(results, logs)
    for r in latest.values():
        changed = revalidate.revalidate(r)
        if changed:
            print(f"collect: {r['directory']} on {r['machine']}: {changed} runs validated differently now", file=sys.stderr)
    first = results[0][1] if results else {}
    meta = next(iter(payloads.values()))["queries"] if payloads else {}

    systems = []
    for machine in sorted({m for m, _ in latest}):
        here = [r for (m, _), r in latest.items() if m == machine]
        geo = metrics.geomeans(here)
        for r in sorted(here, key=lambda r: (geo[r["directory"]] is None, geo[r["directory"]] or 0)):
            translated = payloads.get(r["directory"], {}).get("translated", {})
            runs = []
            for e in r["executions"]:
                run = {k: e.get(k) for k in ("id", "repeat", "status", "start", "time", "reported_time")}
                if e.get("detail"):
                    run["detail"] = e["detail"]
                if e["status"] == "wrong" and e["repeat"] == 1 and e["id"] in r.get("outputs", {}):
                    run["output"] = r["outputs"][e["id"]]
                runs.append(run)
            systems.append({
                "directory": r["directory"], "system": r.get("system"), "machine": machine,
                "proprietary": r.get("proprietary"), "tuned": r.get("tuned"), "tags": r.get("tags", []),
                "repo": r.get("repo"), "branch": r.get("branch"), "commit": r.get("commit"),
                "translator": r.get("translator") or translated.get("translator"),
                "translations": {q["id"]: q["sql"] for q in translated.get("queries", [])},
                "load_time": r.get("load_time"), "data_size": r.get("data_size"),
                "data_size_after": r.get("data_size_after"),
                "total_time": r["total_time"], "penalized_time": round(metrics.penalized_time(r), 3),
                "geomean": round(geo[r["directory"]], 4) if geo[r["directory"]] is not None else None,
                "counts": r["counts"], "revalidated": r.get("revalidated", False),
                "error_rate": r.get("error_rate"), "restarts": r.get("restarts", 0),
                "reference": r.get("reference", {}), "runs": runs,
            })

    # The systems of the group without a result on a machine type: the error
    # from the log of the machine. Without a log either, the machine may
    # still run: the entry is "pending". The machine types are the ones that
    # the launcher stored and the ones that reported.
    machines = sorted(set(expected) | {m for m, _ in latest} | {l["machine"] for l in logs if l["machine"]})
    missing = []
    for system in sorted(payloads):
        translated = payloads[system].get("translated", {})
        for machine in machines or [None]:
            if (machine, system) in latest:
                continue
            log = next((l for l in reversed(logs) if l["system"] == system and l["machine"] == machine), None)
            entry = {"directory": system, "machine": machine,
                     "error": last_error(log["content"]) if log else "no result and no log yet"}
            if not log:
                entry["pending"] = True
            # The queries as translated for the system, to run it again (lib/payload.py restore).
            entry["translator"] = translated.get("translator")
            entry["translations"] = {q["id"]: q["sql"] for q in translated.get("queries", [])}
            missing.append(entry)

    # The requirements of the Production category (lib/production.py); a
    # system without a result fails them on the machine type of its launch.
    failed = [m for m in missing if m["machine"] and not m.get("pending")]
    verdicts = []
    for machine in sorted({m for m, _ in latest} | {m["machine"] for m in failed}):
        for v in production.check([r for (m, _), r in latest.items() if m == machine], machine,
                                  [m for m in failed if m["machine"] == machine]):
            verdicts.append({"machine": machine, **v, "demote": production.demote(v)})

    day = (launched or (logs[0]["t"] if logs else "")).split(" ")[0]
    return {
        "group": group, "date": day, "launched": launched, "launch_url": launch_url, "machines": machines,
        "rows": first.get("rows"), "repeats": first.get("repeats"), "parallel": first.get("parallel"),
        "query_timeout": first.get("query_timeout"), "seed": first.get("seed"),
        "clickhouse_version": first.get("clickhouse_version"),
        "generation": {k: meta.get(k) for k in ("model", "generated", "valid", "rejected", "coverage")},
        # "clickhouse": the query as adapted for ClickHouse, which the reference runs.
        "queries": [{k: q.get(k) for k in ("id", "sql", "clickhouse", "features", "description")}
                    for q in meta.get("queries", [])],
        "systems": systems, "missing": missing, "production": verdicts,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--since-hours", type=int, default=24)
    parser.add_argument("--group", nargs="*")
    parser.add_argument("--sink", default="https://play.clickhouse.com/?user=sink")
    args = parser.parse_args()
    groups = args.group or recent_groups(args.sink, args.since_hours)
    for group in groups:
        # The rows of the sink come from anyone, and a row that is not what a
        # machine sends can fail anywhere below. Its group is left as it is
        # stored, with a warning; the other groups are collected. A sink
        # that does not answer is another matter: that stops the run.
        try:
            data = collect(args.sink, group)
            # The whole text first: a file is written whole or not at all.
            text = None if data is None or not data["date"] else \
                (json.dumps(data, indent=1, ensure_ascii=False) + "\n").encode()
        except (ValueError, TypeError, LookupError, AttributeError, ArithmeticError) as e:
            message = " ".join(f"collect: {group} is not collected: {type(e).__name__}: {e}".split())[:500]
            print(message, file=sys.stderr)
            if os.environ.get("GITHUB_ACTIONS"):
                print("::warning::" + message.replace("%", "%25"), file=sys.stderr)
            continue
        if text is None:
            print(f"collect: nothing for {group}", file=sys.stderr)
            continue
        path = os.path.join(HERE, "results", data["date"].replace("-", ""), f"{group}.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(text)
        print(os.path.relpath(path, os.path.dirname(HERE)))


if __name__ == "__main__":
    main()
