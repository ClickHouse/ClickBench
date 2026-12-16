"""The check of a group file before a whitepaper is made of it.

The file (random/results/YYYYMMDD/<group>.json) is built by the collector
from sink.data, a table that accepts inserts from anyone on the Internet, and
it is committed without a review. The documents made of it are published, and
they are built in a workflow that holds the key of a model provider. So the
file is not trusted: conform() returns a copy of it with the known fields
only, each of its own type and form, and raises Invalid for anything else.
What the documents show therefore went through this file; a field that is
not listed here does not reach them.

  conform(group)    the checked copy of a loaded group file

The names, numbers and identifiers are restricted to their form, and so are
the texts that the launcher wrote (SQL, descriptions): a file where they are
not of that form is refused. The texts that a machine sent (the error
messages, the beginning of a wrong output) can have anything, as the systems
print anything: they are not refused but cleaned - the color codes are
removed, a control character becomes U+FFFD, a long text is cut. All the
texts are escaped where they are shown.

A field that the documents do not use is not listed, so that it cannot be
the reason to refuse a file.
"""

import math
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import result_checks  # noqa: E402


class Invalid(ValueError):
    pass


STATUSES = ("ok", "wrong", "error", "timeout", "unsupported", "unverified")

GROUP = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
DATE = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
MACHINE = r"[a-z0-9][a-z0-9.-]{1,30}"
DIRECTORY = r"[a-z0-9][a-z0-9_.-]{0,63}"
# As the launcher numbers them. An id is also an anchor of the report.
QUERY_ID = r"q[0-9]{3,6}"
LAUNCH_URL = r"https://github\.com/[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}/actions/runs/[0-9]{1,20}"

# What a free text may not have: the control characters except the tab and
# the line breaks, the Unicode line separators and the controls of the text
# direction, which make a text read differently from what it is, and half of
# a surrogate pair, which cannot be written as UTF-8.
UNSAFE_FREE = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069\ud800-\udfff]")
COLOR_CODE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
REPLACEMENT = "\ufffd"


def fail(where, what):
    raise Invalid(f"{where}: {what}")


def pattern(regex):
    compiled = re.compile(regex)

    def check(value, where):
        # fullmatch: "$" would accept a line break at the end.
        if not isinstance(value, str) or not compiled.fullmatch(value):
            fail(where, f"expected the form {regex}, got {describe(value)}")
        return value
    return check


def choice(*values):
    def check(value, where):
        if not isinstance(value, str) or value not in values:
            fail(where, f"expected one of {', '.join(values)}, got {describe(value)}")
        return value
    return check


def name(max_length):
    """A name: plain text of one line (result_checks.is_plain_text)."""
    def check(value, where):
        if not result_checks.is_plain_text(value, max_length) or not value.strip() or UNSAFE_FREE.search(value):
            fail(where, f"expected a name of up to {max_length} characters, got {describe(value)}")
        return value
    return check


def line(max_length):
    """A text of one line of any content: it is escaped where it is shown."""
    def check(value, where):
        if not isinstance(value, str) or not value.strip() or len(value) > max_length \
                or UNSAFE_FREE.search(value) or re.search(r"[\t\n\r]", value):
            fail(where, f"expected a line of up to {max_length} characters, got {describe(value)}")
        return value
    return check


def free(max_length):
    """A text of any content: it is escaped where it is shown."""
    def check(value, where):
        if not isinstance(value, str) or len(value) > max_length or UNSAFE_FREE.search(value):
            fail(where, f"expected a text of up to {max_length} characters without control characters, got {describe(value)}")
        return value
    return check


def message(max_length):
    """A text that a machine sent - an error of a system, a part of its
    output: cleaned, not refused. See the top of the file."""
    def check(value, where):
        if not isinstance(value, str):
            fail(where, f"expected a text, got {describe(value)}")
        # Cut before it is looked at: the text can be of any length.
        text = UNSAFE_FREE.sub(REPLACEMENT, COLOR_CODE.sub("", value[:4 * max_length]))
        return text if len(text) <= max_length else text[:max_length - 1] + "…"
    return check


def number(minimum=0, maximum=None, integer=False):
    def check(value, where):
        # isfinite is asked only of a float: of an integer of hundreds of digits it raises.
        if isinstance(value, bool) or not isinstance(value, int if integer else (int, float)) \
                or (isinstance(value, float) and not math.isfinite(value)) \
                or value < minimum or (maximum is not None and value > maximum):
            kind = "an integer" if integer else "a number"
            fail(where, f"expected {kind} from {minimum}{'' if maximum is None else f' to {maximum}'}, got {describe(value)}")
        return value
    return check


def boolean(value, where):
    if not isinstance(value, bool):
        fail(where, f"expected true or false, got {describe(value)}")
    return value


def optional(check):
    return lambda value, where: None if value is None else check(value, where)


def array(item, max_items):
    def check(value, where):
        if not isinstance(value, list) or len(value) > max_items:
            fail(where, f"expected a list of up to {max_items} items")
        return [item(v, f"{where}[{i}]") for i, v in enumerate(value)]
    return check


def mapping(key, item, max_items):
    def check(value, where):
        if not isinstance(value, dict) or len(value) > max_items:
            fail(where, f"expected an object of up to {max_items} keys")
        return {key(k, f"{where} (key)"): item(v, f"{where}.{describe(k)}") for k, v in value.items()}
    return check


def record(required, optional_fields=None):
    """An object with these fields; the fields that are not listed are
    dropped. An optional field that is absent or null is None in the copy,
    or the given default: {"field": (check, default)}."""
    optional_fields = optional_fields or {}

    def check(value, where):
        if not isinstance(value, dict):
            fail(where, "expected an object")
        out = {}
        for field, item in required.items():
            if field not in value:
                fail(where, f"the field {field} is missing")
            out[field] = item(value[field], f"{where}.{field}")
        for field, item in optional_fields.items():
            item, default = item if isinstance(item, tuple) else (item, None)
            if value.get(field) is None:
                out[field] = default() if callable(default) else default
            else:
                out[field] = item(value[field], f"{where}.{field}")
        return out
    return check


def describe(value):
    text = value if isinstance(value, str) else repr(value)
    return result_checks.describe(text)


SECONDS = number(0, 10 * result_checks.MAX_SECONDS)
COUNT = number(0, 10 ** 9, integer=True)
BYTES = number(0, 10 ** 15)
QUERY = pattern(QUERY_ID)
SQL = free(20000)
TRANSLATIONS = (mapping(QUERY, optional(SQL), 1000), dict)

RUN = record(
    {"id": QUERY, "repeat": number(1, 100, integer=True), "status": choice(*STATUSES), "time": SECONDS},
    {"detail": message(2000), "output": message(10000)})

SYSTEM = record(
    {"directory": pattern(DIRECTORY), "machine": pattern(MACHINE),
     "total_time": SECONDS, "counts": mapping(choice(*STATUSES), COUNT, len(STATUSES)),
     "runs": array(RUN, 100000)},
    {"system": name(100), "commit": pattern(r"[0-9a-f]{7,40}"),
     "tags": (array(name(60), 50), list), "proprietary": choice("yes", "no"), "tuned": choice("yes", "no"),
     "translator": name(100), "translations": TRANSLATIONS,
     "load_time": SECONDS, "data_size": BYTES, "restarts": COUNT,
     "reference": (mapping(QUERY, record({"status": choice(*STATUSES)}, {"time": SECONDS}), 1000), dict)})

MISSING = record(
    {"directory": pattern(DIRECTORY), "error": message(5000)},
    {"machine": pattern(MACHINE), "pending": boolean, "translator": name(100), "translations": TRANSLATIONS})

GAP = number(-10 ** 9, 10 ** 9)
VERDICT = record(
    {"machine": pattern(MACHINE), "directory": pattern(DIRECTORY), "passes": boolean},
    {"category": pattern(r"[a-z][a-z0-9_-]{0,29}"), "level": pattern(r"[a-z][a-z0-9_-]{0,29}"),
     "baseline": pattern(DIRECTORY),
     "reasons": (array(message(1000), 50), list),
     "crashed": COUNT, "restarts": COUNT, "timeouts": COUNT,
     "random_gap": GAP, "standard_gap": GAP, "widening": GAP})

GENERATION = record({}, {"model": name(100), "generated": COUNT, "valid": COUNT,
                          "rejected": (mapping(line(300), COUNT, 1000), dict)})

GROUP_FILE = record(
    {"group": pattern(GROUP), "date": pattern(DATE),
     "rows": number(1, 10 ** 13, integer=True), "repeats": number(1, 100, integer=True),
     "parallel": number(1, 1000, integer=True), "query_timeout": number(1, result_checks.MAX_SECONDS, integer=True),
     "seed": pattern(r"[0-9a-f]{1,64}"), "clickhouse_version": pattern(r"[0-9A-Za-z][0-9A-Za-z._+-]{0,63}"),
     "queries": array(record({"id": QUERY, "sql": SQL},
                             {"clickhouse": SQL, "description": (free(1000), ""),
                              "features": (array(pattern(r"[a-z0-9_]{1,40}"), 50), list)}),
                      1000),
     "systems": array(SYSTEM, 500)},
    {"launched": pattern(DATE + r" [0-9]{2}:[0-9]{2}:[0-9]{2}"), "launch_url": pattern(LAUNCH_URL),
     "machines": (array(pattern(MACHINE), 100), list),
     "generation": (GENERATION, lambda: GENERATION({}, "$.generation")),
     "missing": (array(MISSING, 500), list), "production": (array(VERDICT, 1000), list)})


def conform(group):
    """The checked copy of a group file, or Invalid."""
    out = GROUP_FILE(group, "$")
    if not out["queries"]:
        fail("$.queries", "the group has no queries")
    ids = [q["id"] for q in out["queries"]]
    if len(set(ids)) != len(ids):
        fail("$.queries", "two queries have the same id")
    known = set(ids)
    seen = set()
    for i, s in enumerate(out["systems"]):
        where = f"$.systems[{i}]"
        if (s["directory"], s["machine"]) in seen:
            fail(where, "the system is listed twice for the machine")
        seen.add((s["directory"], s["machine"]))
        runs = set()
        for j, r in enumerate(s["runs"]):
            if r["id"] not in known:
                fail(f"{where}.runs[{j}].id", f"not a query of the group: {describe(r['id'])}")
            if (r["id"], r["repeat"]) in runs:
                fail(f"{where}.runs[{j}]", "the run is listed twice")
            runs.add((r["id"], r["repeat"]))
        if not runs:
            fail(f"{where}.runs", "the system has no runs")
        # The counts are the counts of the runs: the documents show both.
        counted = {status: sum(1 for r in s["runs"] if r["status"] == status) for status in STATUSES}
        if any(s["counts"].get(status, 0) != n for status, n in counted.items()):
            fail(f"{where}.counts", "not the counts of the runs")
    return out
