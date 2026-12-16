#!/usr/bin/env python3
"""Matched-series counts from the deterministic dataset.

Run: python3 -m lib.test_series_matched
"""

from __future__ import annotations

import re
import sys

from lib.query_runner import parse_queries
from lib.series_matched import (
    QUERIES_PATH,
    count_matched_series,
    extract_selectors,
    matches,
    parse_matchers,
)

_BARE_SELECTOR = re.compile(r"^\s*[A-Za-z_:][A-Za-z0-9_:]*\s*(\{[^}]*\})?\s*$")


def _queries():
    return {q["name"]: q for q in parse_queries(QUERIES_PATH)}


def _metrics(expr):
    return [metric for metric, _body in extract_selectors(expr)]


def test_extracts_selectors_from_joins_and_aggregations():
    queries = _queries()
    assert _metrics(queries["r03_rec_cpu_sum_irate"]["query"]) == [
        "container_cpu_usage_seconds_total",
        "kube_pod_info",
    ]
    assert _metrics(queries["r06_rec_pod_owner_relabel"]["query"]) == [
        "kube_pod_owner",
        "kube_replicaset_owner",
    ]
    assert _metrics(queries["r07_rec_pod_owner_job_or"]["query"]) == [
        "kube_pod_owner",
        "kube_pod_owner",
    ]
    assert _metrics(queries["r08_alert_pod_not_ready"]["query"]) == [
        "kube_pod_status_phase",
        "kube_pod_owner",
        "kube_pod_status_phase",
    ]


def test_skips_ranges_offsets_and_grouping_labels():
    assert _metrics('max_over_time(sum(rate(m{a="1"}[5m]))[1h:30s])') == ["m"]
    assert _metrics("sum by (ns) (m offset 24h)") == ["m"]
    assert _metrics("1 - sum without (mode) (m) / count without (cpu, mode) (n)") == ["m", "n"]
    assert _metrics("sum(m) by (ns) > bool 0") == ["m"]
    assert extract_selectors('{__name__="m"}') == [("", '__name__="m"')]


def test_matcher_semantics():
    labels = {"__name__": "m", "namespace": "ns-1", "image": "x"}
    assert matches(labels, parse_matchers('image!=""'))
    assert not matches({"__name__": "m"}, parse_matchers('image!=""'))
    assert matches(labels, parse_matchers('namespace=~"ns-.*"'))
    assert not matches(labels, parse_matchers('namespace=~"ns"'))
    assert matches(labels, parse_matchers('namespace!~"ns"'))
    assert matches(labels, parse_matchers('missing=""'))


def test_rejects_unparsable_matchers():
    try:
        parse_matchers("namespace ns-1")
    except ValueError:
        return
    raise AssertionError("expected ValueError")


def test_size_s_counts():
    queries = parse_queries(QUERIES_PATH)
    counts = count_matched_series(1, queries)
    assert set(counts) == {q["name"] for q in queries}
    assert counts["r01_select_pod_info"] == 10
    assert counts["r02_select_container_mem_regex"] == 400
    assert counts["r03_rec_cpu_sum_irate"] == 600


# The series that Prometheus returned for the bare-selector queries at size S
# (data_fingerprint.num_series of a Prometheus result).
PROMETHEUS_S_NUM_SERIES = {
    "r01_select_pod_info": 10,
    "r02_select_container_mem_regex": 400,
    "s01_stat_cpu_utilisation": 1,
    "d02_7d_node_mem_avail": 10,
    "d05_30d_workload_ws": 10,
}


def test_bare_selectors_match_prometheus_result_series():
    queries = parse_queries(QUERIES_PATH)
    counts = count_matched_series(1, queries)
    bare = [q["name"] for q in queries if _BARE_SELECTOR.match(q["query"])]
    assert sorted(bare) == sorted(PROMETHEUS_S_NUM_SERIES)
    for name in bare:
        assert counts[name] == PROMETHEUS_S_NUM_SERIES[name], (name, counts[name])


def main():
    test_extracts_selectors_from_joins_and_aggregations()
    test_skips_ranges_offsets_and_grouping_labels()
    test_matcher_semantics()
    test_rejects_unparsable_matchers()
    test_size_s_counts()
    test_bare_selectors_match_prometheus_result_series()
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
