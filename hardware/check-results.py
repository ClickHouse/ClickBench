#!/usr/bin/env python3
"""Checks the rows of the hardware benchmark from the sink and writes the result files.

Usage: check-results.py <rows.jsonl> <number of queries> [<output directory>]

The input has one row of sink.data per line, as {"content": "..."}, the latest
row first (see collect-new-results.sh). The latest valid result of every
instance type is written to <output directory>/aws_<instance type>.json
(default: results), and the instance types are printed, one per line.

The sink accepts inserts from anyone on the Internet, so a row is only a claim
that a benchmark ran. The result files are merged without a review and their
content is shown on the website, so nothing of a row is copied into a file as
it is: every field must be exactly what cloud-init.sh.in sends, and the file
is built from the checked values. A row that is anything else is skipped.
"""

import datetime
import json
import math
import os
import re
import sys

# An EC2 instance type, as the machine reads it from its metadata: c8gd.48xlarge,
# c7i-flex.16xlarge, u7i-12tb.224xlarge, c7a.metal-48xl. It becomes a part of
# the file name.
INSTANCE_TYPE = re.compile(
    r"[a-z][a-z0-9]{0,11}(-[a-z0-9]{1,12})?"
    r"\.(nano|micro|small|medium|large|[0-9]{0,3}xlarge|metal(-[0-9]{1,3}xl)?)")

# The comment is composed by cloud-init.sh.in from the instance type, the CPU
# model as lscpu prints it, the numbers of vCPU and GiB of memory, the storage
# and the ClickHouse version:
#   AWS c8ib.96xlarge (Intel(R) Xeon(R) 6975P-C), 384 vCPU, 744 GiB RAM,
#   500 GB EBS gp3 (16000 IOPS, 1000 MB/s), ClickHouse 26.10.1.1888
# None of it needs a character outside of this set.
COMMENT = re.compile(r"[A-Za-z0-9 .,:;()@/_+-]{1,300}")

DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

# The tags cloud-init.sh.in can send; the first two are always there.
TAGS = {"cloud", "aws", "arm", "x86", "intel", "amd", "nvme", "ebs"}

MAX_SECONDS = 24 * 60 * 60


class Invalid(Exception):
    pass


def check_row(r, num_queries, today=None):
    """(instance type, the fields of the result file, the result) from a row
    of the sink, or Invalid."""
    if not isinstance(r, dict):
        raise Invalid("not an object")
    instance_type = r.get("instance_type")
    if not isinstance(instance_type, str) or not INSTANCE_TYPE.fullmatch(instance_type):
        raise Invalid("instance_type is not an EC2 instance type")

    # The machine names itself 'AWS <instance type>'.
    machine = "AWS " + instance_type
    if r.get("machine") != machine:
        raise Invalid("machine is not 'AWS <instance type>'")

    comment = r.get("comment")
    if (not isinstance(comment, str) or not COMMENT.fullmatch(comment)
            or not comment.startswith(machine + " (")):
        raise Invalid("comment is not what cloud-init.sh.in composes")

    time = r.get("time")
    if not isinstance(time, str) or not DATE.fullmatch(time):
        raise Invalid("time is not a date")
    try:
        day = datetime.date.fromisoformat(time)
    except ValueError:
        raise Invalid("time is not a date")
    today = today or datetime.datetime.now(datetime.timezone.utc).date()
    if not today - datetime.timedelta(days=31) <= day <= today + datetime.timedelta(days=1):
        raise Invalid("time is not a recent date")

    tags = r.get("tags")
    if (not isinstance(tags, list) or not all(isinstance(t, str) for t in tags)
            or len(set(tags)) != len(tags) or not {"cloud", "aws"} <= set(tags) <= TAGS):
        raise Invalid("tags are not the ones cloud-init.sh.in sends")

    result = r.get("result")
    if not isinstance(result, list) or len(result) != num_queries:
        raise Invalid(f"result is not an array of {num_queries} queries")
    any_time = False
    for q in result:
        if not isinstance(q, list) or len(q) != 3:
            raise Invalid("a query of the result is not an array of three runs")
        for v in q:
            if v is None:
                continue
            # bool is an int in Python, and json.loads accepts NaN and Infinity.
            if (isinstance(v, bool) or not isinstance(v, (int, float))
                    or not math.isfinite(v) or not 0 <= v <= MAX_SECONDS):
                raise Invalid("a run time is not a number of seconds")
            any_time = True
    if not any_time:
        raise Invalid("no query has a time")

    return instance_type, {"machine": machine, "comment": comment, "time": time, "tags": tags}, result


def result_file(fields, result):
    """The text of a result file, in the format of the hand-made ones: one query per line."""
    rows = ",\n".join("    [" + ", ".join("null" if v is None else json.dumps(v) for v in q) + "]" for q in result)
    text = json.dumps(fields, indent=2)[:-2] + ',\n  "result": [\n' + rows + "\n  ]\n}\n"
    json.loads(text)  # sanity check
    return text


def main():
    rows_path, num_queries = sys.argv[1], int(sys.argv[2])
    output = sys.argv[3] if len(sys.argv) > 3 else "results"

    results = {}
    rejected = 0
    with open(rows_path, encoding="utf-8") as rows:
        for line in rows:  # the latest row first
            if not line.strip():
                continue
            try:
                instance_type, fields, result = check_row(json.loads(json.loads(line)["content"]), num_queries)
            except (Invalid, ValueError, KeyError, TypeError, RecursionError) as e:
                # A row from somebody else, or of a broken run. The reason is
                # printed without any text of the row: it goes to the log of
                # the job, where a line can be a command for the runner.
                rejected += 1
                if rejected <= 20:
                    reason = e if isinstance(e, Invalid) else "not a JSON object"
                    print(f"rejected a row of the sink: {reason}", file=sys.stderr)
                continue
            results.setdefault(instance_type, result_file(fields, result))
    if rejected:
        print(f"rejected {rejected} row(s) of the sink in total", file=sys.stderr)

    for instance_type, text in sorted(results.items()):
        with open(os.path.join(output, f"aws_{instance_type}.json"), "w") as f:
            f.write(text)
        print(instance_type)


if __name__ == "__main__":
    main()
