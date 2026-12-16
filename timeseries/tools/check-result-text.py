#!/usr/bin/env python3
"""Reject a fetched result whose text validate-results.py would refuse.

The sink is world-writable, so a fetched result file is untrusted, and the
"Validate results" workflow does not run on the pull request of the
collector: a pull request opened with GITHUB_TOKEN starts no workflows. So
the collector applies the same check before it commits: strict JSON (no key
twice, no NaN), and plain text in every string, except the error messages of
the queries (see TIMESERIES_ERRORS in validate-results.py).

    tools/check-result-text.py <result.json> [...]

Paths are relative to timeseries/. Prints one tab-separated verdict per path:

    KEEP<TAB><path><TAB>
    REJECT<TAB><path><TAB><reason>

A reason names the location of a string, never its text: it goes to the log
of the job, where a line can be a command for the runner.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
import result_checks  # noqa: E402

spec = importlib.util.spec_from_file_location("validate_results", REPO / "validate-results.py")
validate_results = importlib.util.module_from_spec(spec)
spec.loader.exec_module(validate_results)


def verdict(path: str) -> tuple[str, str]:
    try:
        text = Path(path).read_text(encoding="utf-8")
        data = result_checks.loads_strict(text)
    except (OSError, ValueError, RecursionError):
        return "REJECT", "not a strict JSON document"
    if not isinstance(data, dict):
        return "REJECT", "not a JSON object"
    problems: list[tuple[str, str, str]] = []
    # validate-results.py tells the timeseries results by their path from the
    # root of the repository.
    validate_results.validate_text(Path("timeseries") / path, data, problems)
    if problems:
        where = problems[0][2].split(" has ", 1)[0]
        return "REJECT", f"{where} has a character that is not allowed in a result"
    return "KEEP", ""


def main(argv: list[str]) -> int:
    for path in argv:
        decision, reason = verdict(path)
        print(f"{decision}\t{path}\t{reason}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
