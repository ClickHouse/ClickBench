#!/usr/bin/env python3
"""Count the dataset series that each PromQL query's selectors match.

The dataset is deterministic and has no series churn, so the count depends
only on the size profile and the query text. It is the union of distinct
series selected by every vector selector in the expression, before any
function, aggregation, or join.

Run: python3 -m lib.series_matched --size L
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
from lib.query_runner import parse_queries
from lib.scale_size import SIZE_ORDER, load_size_config
from lib.stream_gen import ClusterModel, args_from_mapping, iter_series_specs

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
QUERIES_PATH = os.path.join(REPO_ROOT, "queries.promql")

_IDENT = re.compile(r"[A-Za-z_:][A-Za-z0-9_:]*")
_NUMBER = re.compile(r"[0-9][0-9A-Za-z_.]*")
_MATCHER = re.compile(
    r'\s*([A-Za-z_][A-Za-z0-9_]*)\s*(=~|!~|!=|=)\s*"((?:[^"\\]|\\.)*)"\s*(?:,|$)'
)
_LABEL_LIST_KEYWORDS = {"by", "without", "on", "ignoring", "group_left", "group_right"}
_KEYWORDS = _LABEL_LIST_KEYWORDS | {"and", "or", "unless", "bool", "offset", "inf", "nan"}


def _skip_string(expr, i):
    quote = expr[i]
    j = i + 1
    while j < len(expr) and expr[j] != quote:
        j += 2 if expr[j] == "\\" else 1
    if j >= len(expr):
        raise ValueError(f"unterminated string at offset {i}: {expr!r}")
    return j + 1


def _skip_space(expr, i):
    while i < len(expr) and expr[i].isspace():
        i += 1
    return i


def _closing(expr, i, close):
    j = expr.find(close, i)
    if j < 0:
        raise ValueError(f"missing {close!r} after offset {i}: {expr!r}")
    return j


def extract_selectors(expr):
    """Return [(metric_name, matcher_body)] for every vector selector in expr.

    metric_name is "" for a bare ``{...}`` selector. matcher_body is the text
    between the braces, or "" when the selector has none.
    """
    out = []
    i, n = 0, len(expr)
    while i < n:
        c = expr[i]
        if c in "\"'`":
            i = _skip_string(expr, i)
            continue
        if c == "[":
            i = _closing(expr, i, "]") + 1
            continue
        if c == "{":
            j = _closing(expr, i, "}")
            out.append(("", expr[i + 1 : j]))
            i = j + 1
            continue
        number = _NUMBER.match(expr, i)
        if number:
            i = number.end()
            continue
        ident = _IDENT.match(expr, i)
        if not ident:
            i += 1
            continue
        tok = ident.group(0)
        k = _skip_space(expr, ident.end())
        nxt = expr[k] if k < n else ""
        if tok in _KEYWORDS:
            if tok in _LABEL_LIST_KEYWORDS and nxt == "(":
                k = _closing(expr, k, ")") + 1
            i = k
            continue
        if nxt == "(":
            i = k
            continue
        follow = _IDENT.match(expr, k)
        if follow and follow.group(0) in ("by", "without"):
            i = k
            continue
        if nxt == "{":
            j = _closing(expr, k, "}")
            out.append((tok, expr[k + 1 : j]))
            i = j + 1
            continue
        out.append((tok, ""))
        i = ident.end()
    return out


def parse_matchers(body):
    """Parse a selector body into [(label, op, value)]."""
    matchers = []
    pos = 0
    body = body.strip()
    while pos < len(body):
        m = _MATCHER.match(body, pos)
        if not m or m.end() == pos:
            raise ValueError(f"cannot parse label matchers: {body[pos:]!r}")
        value = bytes(m.group(3), "utf-8").decode("unicode_escape")
        if m.group(2) in ("=~", "!~"):
            value = re.compile(r"^(?:" + value + r")$")
        matchers.append((m.group(1), m.group(2), value))
        pos = m.end()
    return matchers


def matches(labels, matchers):
    for name, op, value in matchers:
        got = labels.get(name, "")
        if op == "=":
            ok = got == value
        elif op == "!=":
            ok = got != value
        elif op == "=~":
            ok = bool(value.match(got))
        else:
            ok = not value.match(got)
        if not ok:
            return False
    return True


def _series_by_metric(scale, step):
    model = ClusterModel(args_from_mapping({"scale": scale, "step": step}))
    by_metric = defaultdict(list)
    for labels, _kind, _params in iter_series_specs(model, step):
        by_metric[labels["__name__"]].append(labels)
    return by_metric


def count_matched_series(scale, queries, step=15):
    """Return {query_name: matched series count} for a dataset scale."""
    by_metric = _series_by_metric(scale, step)
    every = [labels for series in by_metric.values() for labels in series]
    counts = {}
    for q in queries:
        seen = set()
        for metric, body in extract_selectors(q["query"]):
            matchers = parse_matchers(body)
            pool = by_metric.get(metric, []) if metric else every
            for labels in pool:
                if matches(labels, matchers):
                    seen.add(id(labels))
        counts[q["name"]] = len(seen)
    return counts


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--size", default="L", choices=SIZE_ORDER)
    ap.add_argument("--queries", default=QUERIES_PATH)
    args = ap.parse_args(argv)
    cfg = load_size_config(args.size)
    queries = parse_queries(args.queries)
    counts = count_matched_series(cfg["scale"], queries, cfg["step"])
    width = max(len(q["name"]) for q in queries)
    for q in queries:
        print(f"{q['name']:<{width}}  {counts[q['name']]:>10,}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
