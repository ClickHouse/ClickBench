"""Prometheus remote-write + HTTP query helpers.

The remote-write / query / result-comparison helpers are adapted from
ClickHouse's integration tests
(tests/integration/test_prometheus_protocols/prometheus_test_utils.py) so the
benchmark talks to ClickHouse and Prometheus exactly the way the upstream tests
do. Only the helpers the benchmark needs are kept, plus a millisecond-native
WriteRequest builder used by the loader.
"""

import http
import json
import math
import os
import sys
import urllib.parse

import requests
import snappy

# Vendored protobuf stubs (prompb + gogoproto) live next to this file.
sys.path.insert(1, os.path.join(os.path.dirname(os.path.realpath(__file__)), "pb2"))
import prompb.remote_pb2 as remote_pb2  # noqa: E402
import prompb.types_pb2 as types_pb2  # noqa: E402


# ---------------------------------------------------------------------------
# Remote write
# ---------------------------------------------------------------------------
def build_write_request(series):
    """Build a remote_pb2.WriteRequest from an iterable of
    (labels: dict[str, str], samples: list[(timestamp_ms: int, value: float)]).

    Samples are emitted in the given order (the loader provides them sorted by
    timestamp, which keeps Prometheus's per-series append in order).
    """
    write_request = remote_pb2.WriteRequest()
    for labels, samples in series:
        ts = types_pb2.TimeSeries()
        for name, value in labels.items():
            ts.labels.append(types_pb2.Label(name=name, value=value))
        for timestamp_ms, value in samples:
            ts.samples.append(types_pb2.Sample(timestamp=int(timestamp_ms), value=float(value)))
        write_request.timeseries.append(ts)
    return write_request


def convert_time_series_to_protobuf(time_series):
    """Compatibility helper: time_series is a list of
    (labels: dict, samples: dict[timestamp_seconds: value]).
    """
    write_request = remote_pb2.WriteRequest()
    for src_labels, src_samples in time_series:
        ts = types_pb2.TimeSeries()
        for name, value in src_labels.items():
            ts.labels.append(types_pb2.Label(name=name, value=value))
        for timestamp, value in src_samples.items():
            ts.samples.append(
                types_pb2.Sample(timestamp=int(round(timestamp * 1000)), value=value)
            )
        write_request.timeseries.append(ts)
    return write_request


def serialize_remote_write(write_request_proto):
    """Serialize + snappy-compress a WriteRequest into the on-wire body."""
    return snappy.compress(write_request_proto.SerializeToString())


def http_auth():
    """Optional HTTP Basic tuple from BENCH_HTTP_USER / BENCH_HTTP_PASSWORD."""
    user = os.environ.get("BENCH_HTTP_USER") or ""
    password = os.environ.get("BENCH_HTTP_PASSWORD")
    if not user:
        return None
    return (user, password if password is not None else "")


def post_remote_write(url, compressed_body):
    """POST an already-serialized+compressed remote-write body. Returns the response."""
    return requests.post(
        url,
        data=compressed_body,
        auth=http_auth(),
        headers={
            "Content-Encoding": "snappy",
            "Content-Type": "application/x-protobuf",
            "User-Agent": "timeseries",
            "X-Prometheus-Remote-Write-Version": "0.1.0",
        },
    )


def check_remote_write_response(response):
    # The spec says the success status SHOULD be 204 No Content; some receivers
    # answer 200. Accept either.
    if response.status_code not in (requests.codes.no_content, requests.codes.ok):
        raise Exception(
            f"remote-write got unexpected status {response.status_code}: {response.text}"
        )


def send_protobuf_to_remote_write(host, port, path, write_request_proto):
    url = f"http://{host}:{port}/{path.strip('/')}"
    response = post_remote_write(url, serialize_remote_write(write_request_proto))
    check_remote_write_response(response)


# ---------------------------------------------------------------------------
# HTTP query API (/api/v1/query and /api/v1/query_range)
# ---------------------------------------------------------------------------
# Ask for an uncompressed response. requests offers "gzip, deflate" by default and
# every system here compresses its answer when asked. The client and the server run
# on the same host, so compression only adds CPU on both sides of the timed request.
# Worse, Ubuntu 24.04's python3-urllib3 (2.0.7-1ubuntu0.8, the CVE-2025-66471 backport
# without the follow-up upstream fix urllib3/urllib3#3736) decodes a chunked gzip body
# in time quadratic in its size: a 331 MB s14 response at L takes 10-46 s to decode
# instead of ~1 s, for every system.
QUERY_HEADERS = {"Accept-Encoding": "identity"}


def get_response_to_http_api(url, auth=None):
    if auth is None:
        auth = http_auth()
    return requests.get(url, auth=auth, headers=QUERY_HEADERS)


def get_response_to_http_api_query(url_base, query, timestamp=None, params=None, auth=None):
    escaped_query = urllib.parse.quote_plus(query, safe="")
    url = f"{url_base}?query={escaped_query}"
    if timestamp is not None:
        url += f"&time={timestamp}"
    for name, value in (params or {}).items():
        url += f"&{urllib.parse.quote_plus(str(name), safe='')}={urllib.parse.quote_plus(str(value), safe='')}"
    return get_response_to_http_api(url, auth=auth)


def get_response_to_http_api_range_query(url_base, query, start, end, step, params=None, auth=None):
    escaped_query = urllib.parse.quote_plus(query, safe="")
    url = f"{url_base}?query={escaped_query}&start={start}&end={end}&step={step}"
    for name, value in (params or {}).items():
        url += f"&{urllib.parse.quote_plus(str(name), safe='')}={urllib.parse.quote_plus(str(value), safe='')}"
    return get_response_to_http_api(url, auth=auth)


def extract_data_from_http_api_response(response, reject_partial=False):
    if response.status_code != requests.codes.ok:
        raise Exception(
            f"query got unexpected status {response.status_code}: {response.text}"
        )
    response_json = response.json()
    status = response_json.get("status")
    if status != "success":
        raise Exception(f"query got unexpected status {status}: {response.text}")
    if reject_partial:
        is_partial = response_json.get("isPartial")
        if is_partial is None and isinstance(response_json.get("data"), dict):
            is_partial = response_json["data"].get("isPartial")
        if is_partial:
            raise Exception("query response isPartial=true")
    return response_json["data"]


# ---------------------------------------------------------------------------
# Result comparison (within float epsilon, NaN/Inf aware)
# ---------------------------------------------------------------------------
def value_close_to(value1, value2, eps, rel_eps=1e-9):
    """Finite values match within a COMBINED tolerance: abs(a-b) <= eps +
    rel_eps*max(|a|,|b|). The relative term is what makes byte-magnitude sums
    (~1e9) comparable -- PromQL and ClickHouse can sum the same series in a
    different order, so the result differs by a float64 ULP (~1e-16 relative),
    which an absolute-only eps of 1e-6 would (wrongly) flag as a mismatch. A
    real discrepancy differs by far more than rel_eps, so this still catches bugs.
    """
    if math.isfinite(value1):
        if not math.isfinite(value2):
            return False
        a, b = float(value1), float(value2)
        return abs(a - b) <= eps + rel_eps * max(abs(a), abs(b))
    elif math.isinf(value1):
        return math.isinf(value2) and (value1 > 0) == (value2 > 0)
    else:
        return math.isnan(value2)


def time_value_pair_close_to(pair1, pair2, eps, rel_eps=1e-9):
    if (
        not isinstance(pair1, list)
        or not isinstance(pair2, list)
        or len(pair1) != 2
        or len(pair2) != 2
    ):
        return False
    ts1, v1 = pair1
    ts2, v2 = pair2
    if float(ts1) != float(ts2):
        return False
    return value_close_to(float(v1), float(v2), eps, rel_eps)


def _result_to_comparable(data):
    """Normalize a /api/v1/query[_range] `data` object into a canonical,
    order-independent structure keyed by sorted label sets.
    """
    if not isinstance(data, dict):
        return None
    result_type = data.get("resultType")
    result = data.get("result")
    if result_type is None or not isinstance(result, list):
        return None
    norm = {}
    for series in result:
        metric = series.get("metric", {})
        key = tuple(sorted(metric.items()))
        if "value" in series:
            norm[key] = ("vector", [series["value"]])
        elif "values" in series:
            norm[key] = ("matrix", series["values"])
    return (result_type, norm)


def http_api_data_close_to(data1, data2, eps=1e-6, rel_eps=1e-9):
    """Compare two `data` objects (already extracted) within a combined
    absolute+relative tolerance. Returns (ok: bool, reason: str).
    """
    c1 = _result_to_comparable(data1)
    c2 = _result_to_comparable(data2)
    if c1 is None or c2 is None:
        # Fall back to scalar/string comparison for non-vector/matrix results.
        return (data1 == data2, "non-vector/matrix result; exact compare")
    rt1, n1 = c1
    rt2, n2 = c2
    if rt1 != rt2:
        return (False, f"resultType differs: {rt1} vs {rt2}")
    if set(n1.keys()) != set(n2.keys()):
        only1 = sorted(str(dict(k)) for k in (set(n1) - set(n2)))
        only2 = sorted(str(dict(k)) for k in (set(n2) - set(n1)))
        return (False, f"series sets differ; only_in_1={only1[:3]} only_in_2={only2[:3]}")
    for key in n1:
        _, v1 = n1[key]
        _, v2 = n2[key]
        if len(v1) != len(v2):
            return (False, f"point count differs for {dict(key)}: {len(v1)} vs {len(v2)}")
        for p1, p2 in zip(v1, v2):
            if not time_value_pair_close_to(p1, p2, eps, rel_eps):
                return (False, f"value differs for {dict(key)}: {p1} vs {p2}")
    return (True, "")
