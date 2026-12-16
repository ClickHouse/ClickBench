"""Checks of the content of result files.

Shared by validate-results.py, which checks the files of pull requests and of
main, and by the collectors, which check what they take from the sink before
they commit it (collect-new-results.py, json/check-results.py).

The result files end up on the website, and many of them are committed without
a review: the collectors build them from sink.data, a table that accepts
inserts from anyone on the Internet. So the files must not be able to carry
anything but plain names and numbers.
"""

import json
import math
import re

# Characters that the names, tags and comments of a result never need, and
# that mean something to what reads them later - HTML, JavaScript, a terminal,
# the log of a workflow, the layout of the text:
# - control characters, including the line breaks and the tab;
# - "<" and ">", which start and end markup, and the backslash, which starts
#   an escape sequence;
# - the Unicode line separators, and the controls of the text direction, which
#   make the text read differently from what it is.
UNSAFE_TEXT = re.compile(
    "[\x00-\x1f\x7f-\x9f<>\\\\  ‎‏‪-‮⁦-⁩]")

# No query of any benchmark here runs for longer than a day.
MAX_SECONDS = 24 * 60 * 60


def is_plain_text(value, max_length=None):
    return (isinstance(value, str) and not UNSAFE_TEXT.search(value)
            and (max_length is None or len(value) <= max_length))


def unsafe_strings(value, where="$"):
    """(location, string) for every string in a JSON value, the keys of the
    objects included, that has a character of UNSAFE_TEXT."""
    if isinstance(value, str):
        if UNSAFE_TEXT.search(value):
            yield where, value
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from unsafe_strings(item, f"{where}[{i}]")
    elif isinstance(value, dict):
        for key, item in value.items():
            if not is_plain_text(key):
                yield f"{where} (key)", key
            yield from unsafe_strings(item, f"{where}.{key}" if is_plain_text(key) else f"{where}.?")


def describe(text, limit=40):
    """A string for an error message: as a Python literal, so that whatever it
    has inside is shown and not interpreted, and cut to a reasonable length."""
    return ascii(text if len(text) <= limit else text[:limit] + "...")


def loads_strict(text):
    """json.loads that refuses what different JSON parsers read differently:
    a key that occurs twice in an object (the first one counts for some
    parsers and the last one for others, so a check and a use can disagree),
    and the constants NaN and Infinity, which are not JSON."""
    def pairs(items):
        result = dict(items)
        if len(result) != len(items):
            raise ValueError("an object has the same key twice")
        return result

    def constant(name):
        raise ValueError(f"{name} is not JSON")

    return json.loads(text, object_pairs_hook=pairs, parse_constant=constant)


def is_number(value, minimum=0, maximum=None):
    """A finite number in the range - not a bool, which is an int in Python.
    isfinite is asked only of a float: of an integer of hundreds of digits it
    raises OverflowError."""
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and (isinstance(value, int) or math.isfinite(value)) and value >= minimum
            and (maximum is None or value <= maximum))


def invalid_runtimes(result, queries, runs=3):
    """Why `result` is not the run times of `queries` queries, `runs` runs
    each, in seconds or null - or None if it is."""
    if not isinstance(result, list) or len(result) != queries:
        return f"result is not an array of {queries} queries"
    for row in result:
        if not isinstance(row, list) or len(row) != runs:
            return f"a query of the result is not an array of {runs} runs"
        for value in row:
            if value is not None and not is_number(value, 0, MAX_SECONDS):
                return "a run time is not a number of seconds"
    return None
