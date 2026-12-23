#!/usr/bin/env python3
"""Checks what collect-new-results.sh takes from the sink and writes the result files of JSONBench.

Usage, in the json/ directory to write into:

    check-results.py results <rows.jsonl> <pull request number, or ''> <main|pr>
    check-results.py failed <failed.tsv>

`results`: the input has one row of sink.data per line, as {"content": "..."},
the latest row first. The latest valid result of every (system, size, machine)
is written to <system>/results/YYYYMMDD/<machine>_bluesky_<size>m.json, and
"<system>/<size>m" is printed for every one of them.

`failed`: the input has the failed runs, as collect-new-results.sh selects them
from the logs: system, size, machine, day, the error message, tab-separated.
A result file with an "error" field is written for every one of them.

The sink accepts inserts from anyone on the Internet, so a row is only a claim
that a benchmark ran, and the result files are shown on the website, most of
them without a review. Nothing of a row is used before it is checked: the row
must be the document that lib/benchmark-common.sh and cloud-init.sh.in compose
(the template of the system and the fields below, each of its own type, with
plain text in the strings), and a result that is published to main must also
describe the system the way its template.json does.

Run it with `python3 -I`: the current directory can be a checkout of a pull
request, and nothing may be imported from it.
"""

import datetime
import json
import os
import re
import sys

# result_checks.py is next to the directory of this script - in the checkout of
# the workflow, not in the current directory.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import result_checks  # noqa: E402

SYSTEM = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
MACHINE = re.compile(r"[a-z0-9][a-z0-9.-]{0,63}")
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
SIZES = (1, 10, 100, 1000)
QUERIES = 5

# What cloud-init.sh.in adds to the result for the collector; not a part of the file.
ENVELOPE = ("kind", "directory", "size", "clickbench_pr", "repo", "branch", "commit")
# The fields of the system's template.json, which the result starts with.
TEMPLATE_FIELDS = ("system", "proprietary", "retains_structure", "tags")
# What lib/benchmark-common.sh adds to the template.
RUN_FIELDS = ("version", "os", "date", "machine", "dataset_size", "num_loaded_documents",
              "load_time", "total_size", "result")


class Invalid(Exception):
    pass


def check_row(r, pr, main):
    """(directory, size, machine, date, the fields of the result file) from a
    row of the sink, or Invalid. None for a valid row of another run: of a
    pull request when the runs of main are collected, and so on."""
    if not isinstance(r, dict) or r.get("kind") != "json-benchmark":
        raise Invalid("not a JSONBench result")

    if not isinstance(r.get("clickbench_pr"), str):
        raise Invalid("clickbench_pr is not a string")
    if pr:
        if r["clickbench_pr"] != pr:
            return None
    elif r["clickbench_pr"] != "" or r.get("repo") != "ClickHouse/ClickBench" or r.get("branch") != "main":
        return None

    directory, size, machine = r.get("directory"), r.get("size"), r.get("machine")
    if not isinstance(directory, str) or not SYSTEM.fullmatch(directory):
        raise Invalid("directory is not the name of a system")
    if isinstance(size, bool) or not isinstance(size, int) or size not in SIZES:
        raise Invalid("size is not a dataset size")
    if not isinstance(machine, str) or not MACHINE.fullmatch(machine):
        raise Invalid("machine is not an instance type")
    if not os.path.isfile(os.path.join(directory, "benchmark.sh")):
        raise Invalid("no such system")

    fields = {k: v for k, v in r.items() if k not in ENVELOPE}
    unknown = [k for k in fields if k not in TEMPLATE_FIELDS + RUN_FIELDS]
    if unknown or not set(RUN_FIELDS) <= set(fields):
        raise Invalid("the fields are not the ones of a result")
    if any(result_checks.unsafe_strings(fields)):
        raise Invalid("a string has a character that is not allowed in a result")

    date = fields["date"]
    if not isinstance(date, str) or not DATE.fullmatch(date):
        raise Invalid("date is not a date")
    try:
        datetime.date.fromisoformat(date)
    except ValueError:
        raise Invalid("date is not a date")

    text = lambda v: isinstance(v, str) and 0 < len(v) <= 100
    count = lambda v: result_checks.is_number(v) and isinstance(v, int)
    tags = fields.get("tags", [])
    checks = (
        ("system", "system" not in fields or text(fields["system"])),
        ("proprietary", fields.get("proprietary", "no") in ("yes", "no")),
        ("retains_structure", fields.get("retains_structure", "no") in ("yes", "no")),
        ("tags", isinstance(tags, list) and len(tags) <= 20 and all(text(tag) and len(tag) <= 50 for tag in tags)),
        ("version", fields["version"] is None or text(fields["version"])),
        ("os", text(fields["os"])),
        ("dataset_size", count(fields["dataset_size"]) and fields["dataset_size"] == size * 1000000),
        ("num_loaded_documents", fields["num_loaded_documents"] is None or count(fields["num_loaded_documents"])),
        ("load_time", result_checks.is_number(fields["load_time"])),
        ("total_size", fields["total_size"] is None or count(fields["total_size"])),
    )
    for field, valid in checks:
        if not valid:
            raise Invalid(f"{field} is not what a result has")
    reason = result_checks.invalid_runtimes(fields["result"], QUERIES)
    if reason:
        raise Invalid(reason)
    if not any(v is not None for q in fields["result"] for v in q):
        raise Invalid("no query has a time")

    # A result of main is published under the name of the system: it must
    # describe the system the way its template.json does. A machine copies
    # these fields from the template of the branch it runs, so for a run of a
    # pull request they are checked by the review, as the template is.
    if main:
        try:
            with open(os.path.join(directory, "template.json"), encoding="utf-8") as f:
                template = json.load(f)
        except (OSError, ValueError):
            raise Invalid("the system has no template.json")
        for field in TEMPLATE_FIELDS:
            if fields.get(field) != template.get(field):
                raise Invalid(f"{field} is not the one of the system's template.json")

    return directory, size, machine, date, fields


def result_file(fields):
    """The text of a result file, in the format of the hand-made ones: one query per line."""
    out = {k: v for k, v in fields.items() if k != "result"}
    rows = ",\n".join("    [" + ", ".join("null" if v is None else json.dumps(v) for v in q) + "]"
                      for q in fields["result"])
    text = json.dumps(out, indent=2)[:-2] + ',\n  "result": [\n' + rows + "\n  ]\n}\n"
    json.loads(text)  # sanity check
    return text


def results(rows_path, pr, main):
    written = {}
    rejected = 0
    with open(rows_path, encoding="utf-8") as rows:
        for line in rows:  # the latest row first
            if not line.strip():
                continue
            try:
                checked = check_row(result_checks.loads_strict(json.loads(line)["content"]), pr, main)
            except (Invalid, ValueError, KeyError, TypeError, RecursionError) as e:
                # A row from somebody else, or of a broken run. The reason is
                # printed without any text of the row: it goes to the log of
                # the job, where a line can be a command for the runner.
                rejected += 1
                if rejected <= 20:
                    reason = e if isinstance(e, Invalid) else "not a JSON object"
                    print(f"rejected a row of the sink: {reason}", file=sys.stderr)
                continue
            if checked is None:
                continue
            directory, size, machine, date, fields = checked
            if (directory, size, machine) in written:
                continue
            path = os.path.join(directory, "results", date.replace("-", ""), f"{machine}_bluesky_{size}m.json")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(result_file(fields))
            written[(directory, size, machine)] = path
            print(path, file=sys.stderr)
    if rejected:
        print(f"rejected {rejected} row(s) of the sink in total", file=sys.stderr)
    for run in sorted({f"{directory}/{size}m" for directory, size, _ in written}):
        print(run)


def failed(failed_path):
    with open(failed_path, encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if not line.strip():
                continue
            parts = line.rstrip("\n").split("\t", 4)
            if len(parts) != 5:
                continue
            directory, size, machine, day, error = parts
            # The query of collect-new-results.sh selects by the same patterns;
            # they are checked again here, where the path is made.
            if (not SYSTEM.fullmatch(directory) or not MACHINE.fullmatch(machine)
                    or size not in map(str, SIZES) or not DATE.fullmatch(day)):
                continue
            template = os.path.join(directory, "template.json")
            if not os.path.isfile(template):
                print(f"skipping {directory}: no such system", file=sys.stderr)
                continue
            with open(template, encoding="utf-8") as f:
                out = {k: v for k, v in json.load(f).items() if k in TEMPLATE_FIELDS}
            # The message is a line of the log, shown on the page as it is:
            # only its plain text is kept.
            error = result_checks.UNSAFE_TEXT.sub(" ", error).strip()
            out.update({"date": day, "machine": machine, "dataset_size": int(size) * 1000000,
                        "error": error or "the run failed"})
            path = os.path.join(directory, "results", day.replace("-", ""), f"{machine}_bluesky_{size}m.json")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(json.dumps(out, indent=2, ensure_ascii=False) + "\n")
            print(f"{path}: failed", file=sys.stderr)


def main():
    if len(sys.argv) == 5 and sys.argv[1] == "results" and sys.argv[4] in ("main", "pr"):
        results(sys.argv[2], sys.argv[3], sys.argv[4] == "main")
    elif len(sys.argv) == 3 and sys.argv[1] == "failed":
        failed(sys.argv[2])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
