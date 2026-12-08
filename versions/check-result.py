#!/usr/bin/env python3
"""Picks the latest valid result of a version from the rows of the sink.

Usage: check-result.py <rows.jsonl> <version> <output file> [<system>]

The input has one row of sink.data per line, as {"content": "..."}, the latest
row first (see fetch-results.sh). The content of the latest row that is a
valid result of the version is written to the output file, as it was sent.
Exits with 1 if there is none.

The system is ClickHouse unless given: DuckDB, StarRocks or CedarDB, whose
results fetch-db-results.sh reads.

The sink accepts inserts from anyone on the Internet, so a row is only a claim
that a benchmark ran, and the result files are merged without a review and
shown on the website. A row is used only if it is the document that
cloud-init.sh.in (cloud-init-db.sh.in for the other systems) sends and nothing
else: the fields of a result, each of its own type, with a version and names
that are safe to make a file name from.

Run it with `python3 -I`, so that nothing is imported from the current directory.
"""

import datetime
import json
import os
import re
import sys

# result_checks.py is next to the directory of this script.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import result_checks  # noqa: E402

# A version as list-versions.sh names it: 26.11.1.2942, 1.1.54310, a bare
# revision number of an old tag (53996), or master.
VERSION = re.compile(r"[0-9]+(\.[0-9]+){0,4}|master")
# What the server of the run reports. A file can be named after it.
ACTUAL_VERSION = re.compile(r"[0-9]+(\.[0-9]+){1,4}")
MACHINE = re.compile(r"[a-z0-9][a-z0-9.-]{0,63}")
DATASET = re.compile(r"[a-z0-9_]{1,30}")
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

FIELDS = {"kind", "version", "actual_version", "machine", "release_date", "system",
          "load_time", "data_size", "result"}
# The number of queries: 349 now, 344 in the runs made before jsonbench was
# added. Every query has the times of two series of three runs.
QUERIES = (344, 349)
RUNS = 6

# The other systems: the directory of the system, and what its versions look
# like in <directory>/versions.tsv (1.5.4, 4.0.12, v2026-06-23).
OTHER_SYSTEMS = {
    "DuckDB": ("duckdb", re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")),
    "StarRocks": ("starrocks", re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")),
    "CedarDB": ("cedardb", re.compile(r"v[0-9]{4}-[0-9]{2}-[0-9]{2}[a-z]?")),
}
# What a server tells about itself, such as "PostgreSQL 16.3 compatible
# CedarDB v2026-06-23, compiled on 2026-06-23, x86_64 build".
MAX_ACTUAL_VERSION_LENGTH = 200


def other_system_queries(directory):
    """The number of queries of another system: the ones of its query sets,
    <directory>/queries/<dataset>.sql, one query per line."""
    queries = os.path.join(os.path.dirname(os.path.abspath(__file__)), directory, "queries")
    count = 0
    for name in os.listdir(queries):
        if name.endswith(".sql"):
            with open(os.path.join(queries, name), encoding="utf-8") as f:
                count += sum(1 for line in f if line.strip())
    return count


class Invalid(Exception):
    pass


def per_dataset(value, valid):
    return (isinstance(value, dict) and len(value) <= 50
            and all(DATASET.fullmatch(name) and (v is None or valid(v)) for name, v in value.items()))


def check(r, version, system="ClickHouse"):
    if not isinstance(r, dict) or r.get("kind") != "versions-benchmark":
        raise Invalid("not a result of the versions benchmark")
    if not set(r) <= FIELDS or not {"version", "result"} <= set(r):
        raise Invalid("the fields are not the ones of a result")

    actual_version = r.get("actual_version")
    if system == "ClickHouse":
        version_format = VERSION
        queries = QUERIES
        # The runs of ClickHouse have no `system` field, the ones of the other
        # systems, which are sent with the same kind, do.
        if r.get("system", "ClickHouse") != "ClickHouse":
            raise Invalid("not a result of ClickHouse")
        if actual_version not in (None, "") and not (isinstance(actual_version, str) and ACTUAL_VERSION.fullmatch(actual_version)):
            raise Invalid("actual_version is not a version")
    else:
        directory, version_format = OTHER_SYSTEMS[system]
        queries = (other_system_queries(directory),)
        if r.get("system") != system:
            raise Invalid(f"not a result of {system}")
        if actual_version not in (None, "") and not result_checks.is_plain_text(actual_version, MAX_ACTUAL_VERSION_LENGTH):
            raise Invalid("actual_version is not plain text")

    if r["version"] != version or not version_format.fullmatch(version):
        raise Invalid("version is not the requested one")
    if not isinstance(r.get("machine"), str) or not MACHINE.fullmatch(r["machine"]):
        raise Invalid("machine is not an instance type")

    release_date = r.get("release_date")
    if release_date not in (None, ""):
        if not isinstance(release_date, str) or not DATE.fullmatch(release_date):
            raise Invalid("release_date is not a date")
        try:
            datetime.date.fromisoformat(release_date)
        except ValueError:
            raise Invalid("release_date is not a date")

    if not per_dataset(r.get("load_time", {}), result_checks.is_number):
        raise Invalid("load_time is not the load times of the datasets")
    # null: the load did not complete; fetch-results.sh skips such a run.
    count = lambda v: result_checks.is_number(v) and isinstance(v, int)
    if r.get("data_size") is not None and not per_dataset(r["data_size"], count):
        raise Invalid("data_size is not the sizes of the datasets")

    result = r["result"]
    if not isinstance(result, list) or len(result) not in queries:
        raise Invalid("result is not an array of all the queries")
    reason = result_checks.invalid_runtimes(result, len(result), RUNS)
    if reason:
        raise Invalid(reason)


def main():
    rows_path, version, output = sys.argv[1:4]
    system = sys.argv[4] if len(sys.argv) > 4 else "ClickHouse"
    if system != "ClickHouse" and system not in OTHER_SYSTEMS:
        sys.exit(f"unknown system: {system}")
    rejected = 0
    with open(rows_path, encoding="utf-8") as rows:
        for line in rows:  # the latest row first
            if not line.strip():
                continue
            try:
                content = json.loads(line)["content"]
                check(result_checks.loads_strict(content), version, system)
            except (Invalid, ValueError, KeyError, TypeError, RecursionError) as e:
                # A row from somebody else, or of a broken run. The reason is
                # printed without any text of the row: it goes to the log of
                # the job, where a line can be a command for the runner.
                rejected += 1
                if rejected <= 5:
                    reason = e if isinstance(e, Invalid) else "not a JSON object"
                    print(f"  rejected a row of the sink: {reason}", file=sys.stderr)
                continue
            with open(output, "w", encoding="utf-8") as f:
                f.write(content)
            return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
