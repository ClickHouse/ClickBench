#!/usr/bin/env python3
"""Run the fixed PromQL query set against a backend's Prometheus HTTP API.

Two modes:
  --validate-only : run each query once; exit non-zero if any query errors
                    (used by run.sh to fail loudly before timing).
  (default)       : run each query --runs times, record latency triples, capture
                    a compact data_fingerprint from the first run, and write results JSON.

Query timing comes from queries.promql as OFFSETS from the dataset start; this
converts each offset to an absolute epoch (manifest.start_unix + offset +
time_shift) so query evaluation aligns with however the data was loaded.

Offset tokens: start | end | end-N | end-1h | end-24h | end-7d | end-30d | <int>.
Negative resolved offsets are clamped to 0 (short smoke windows).

Also prints latency lines to stdout: one `[r1, r2, r3],` per query.
"""

import argparse
import hashlib
import json
import os
import re
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
from lib import prom_io


HEADER_KEYS = ("name", "type", "at", "start", "end", "step", "source", "note", "horizon")

_DURATION_RE = re.compile(
    r"^(?:end-(?P<end_dur>.+)|start\+(?P<start_dur>.+)|(?P<bare>.+))$",
    re.IGNORECASE,
)


def parse_duration_seconds(token):
    """Parse 3600 | 1h | 24h | 7d | 30d | 5m into seconds."""
    s = str(token).strip().lower()
    if s.isdigit() or (s.startswith("-") and s[1:].isdigit()):
        return int(s)
    m = re.fullmatch(r"(\d+)(ms|s|m|h|d)", s)
    if not m:
        raise ValueError(f"unrecognized duration {token!r}")
    n, unit = int(m.group(1)), m.group(2)
    mult = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400}[unit]
    return int(n * mult)


def parse_queries(path):
    """Parse queries.promql into a list of dicts with headers + expr."""
    queries = []
    headers = {}
    expr_lines = []

    def flush():
        nonlocal headers, expr_lines
        if expr_lines and headers.get("name"):
            queries.append({**headers, "query": " ".join(expr_lines)})
        headers = {}
        expr_lines = []

    with open(path) as f:
        for raw in f:
            line = raw.rstrip("\n")
            if not line.strip():
                flush()
                continue
            if line.lstrip().startswith("#"):
                comment = line.lstrip()[1:].strip()
                if ":" in comment:
                    key, _, value = comment.partition(":")
                    key = key.strip()
                    if key in HEADER_KEYS:
                        headers[key] = value.strip()
                continue
            expr_lines.append(line.strip())
    flush()
    return queries


def _offset(val, window_s):
    """Resolve an offset field to seconds from window start, clamped to [0, window_s]."""
    s = str(val).strip().lower()
    if s == "start":
        off = 0
    elif s == "end":
        off = window_s
    elif s.startswith("end-"):
        off = window_s - parse_duration_seconds(s[4:])
    elif s.startswith("start+"):
        off = parse_duration_seconds(s[6:])
    else:
        # Plain integer or duration from start
        try:
            off = int(s)
        except ValueError:
            off = parse_duration_seconds(s)
    if off < 0:
        off = 0
    if off > window_s:
        off = window_s
    return off


def absolute_times(q, start_unix, shift, window_s):
    """Return a dict of the absolute epoch times needed to run query q."""
    if q["type"] == "instant":
        return {"time": start_unix + _offset(q["at"], window_s) + shift}
    elif q["type"] == "range":
        return {
            "start": start_unix + _offset(q["start"], window_s) + shift,
            "end": start_unix + _offset(q["end"], window_s) + shift,
            "step": int(q["step"]),
        }
    raise Exception(f"unknown query type {q['type']!r} for {q.get('name')}")


def run_once(api_base, q, times, extra_params=None, auth=None):
    """Run one query, returning (latency_seconds, response)."""
    t0 = time.perf_counter()
    if q["type"] == "instant":
        resp = prom_io.get_response_to_http_api_query(
            f"{api_base}/query",
            q["query"],
            timestamp=times["time"],
            params=extra_params,
            auth=auth,
        )
    else:
        resp = prom_io.get_response_to_http_api_range_query(
            f"{api_base}/query_range",
            q["query"],
            times["start"],
            times["end"],
            times["step"],
            params=extra_params,
            auth=auth,
        )
    latency = time.perf_counter() - t0
    return latency, resp


def fingerprint_data(data, eps=1e-6, rel_eps=1e-9):
    """Compact, compare-stable digest of a PromQL data object.

    Rounds values at a scale derived from eps/rel_eps so float-order noise that
    still passes value_close_to produces the same fingerprint.
    """
    if not isinstance(data, dict):
        return {
            "num_series": 0,
            "num_values": 0,
            "result_type": None,
            "sha256": hashlib.sha256(b"null").hexdigest(),
        }
    result_type = data.get("resultType")
    result = data.get("result") or []
    parts = []
    num_values = 0
    for series in result:
        metric = series.get("metric") or {}
        key = tuple(sorted((str(k), str(v)) for k, v in metric.items()))
        pairs = []
        if "value" in series:
            pairs = [series["value"]]
        elif "values" in series:
            pairs = series["values"]
        rounded = []
        for pair in pairs:
            ts, v = float(pair[0]), float(pair[1])
            # Quantize relative to magnitude so abs+rel tolerance collapses.
            scale = eps + rel_eps * max(abs(v), 1.0)
            qv = round(v / scale) * scale if scale > 0 else v
            rounded.append((ts, qv))
            num_values += 1
        parts.append((key, tuple(rounded)))
    parts.sort(key=lambda x: x[0])
    h = hashlib.sha256()
    h.update(str(result_type).encode())
    for key, rounded in parts:
        h.update(repr(key).encode())
        for ts, v in rounded:
            h.update(struct.pack("<dd", ts, v))
    return {
        "num_series": len(result),
        "num_values": num_values,
        "result_type": result_type,
        "sha256": h.hexdigest(),
    }


def fingerprints_equal(fp1, fp2):
    if not fp1 or not fp2:
        return False, "missing fingerprint"
    if fp1.get("num_series") != fp2.get("num_series"):
        return False, f"num_series {fp1.get('num_series')} vs {fp2.get('num_series')}"
    if fp1.get("num_values") != fp2.get("num_values"):
        return False, f"num_values {fp1.get('num_values')} vs {fp2.get('num_values')}"
    if fp1.get("sha256") != fp2.get("sha256"):
        return False, f"sha256 {fp1.get('sha256')[:12]}… vs {fp2.get('sha256')[:12]}…"
    return True, ""


def select_queries(queries, names):
    """Select named queries while preserving suite order."""
    if not names:
        return list(queries)
    wanted = set(names)
    by_name = {q["name"]: q for q in queries}
    missing = [name for name in names if name not in by_name]
    if missing:
        raise ValueError(f"unknown query name(s): {', '.join(missing)}")
    return [q for q in queries if q["name"] in wanted]


def merge_fragments(
    fragment_paths,
    lifecycle_path,
    expected_names,
    subset=False,
    instrumentation=None,
):
    """Merge one-query result fragments and validate lifecycle completeness."""
    if not subset and len(expected_names) != 40:
        raise ValueError(f"true-cold suite requires 40 queries, found {len(expected_names)}")
    if subset and not expected_names:
        raise ValueError("true-cold subset requires at least one query")
    query_by_name = {}
    common = None
    for path in fragment_paths:
        with open(path) as f:
            fragment = json.load(f)
        if fragment.get("runs") != 3:
            raise ValueError(f"fragment {path} does not record three runs")
        if len(fragment.get("queries") or []) != 1:
            raise ValueError(f"fragment {path} does not contain exactly one query")
        if common is None:
            common = {k: v for k, v in fragment.items() if k != "queries"}
        for query in fragment.get("queries") or []:
            name = query.get("name")
            latencies = query.get("latencies")
            if not isinstance(latencies, list) or len(latencies) != 3:
                raise ValueError(f"query {name} does not contain three latency slots")
            run_errors = {item.get("run") for item in query.get("run_errors") or []}
            for index, latency in enumerate(latencies, 1):
                if latency is None and index not in run_errors:
                    raise ValueError(
                        f"query {name} latency slot {index} lacks a result or explicit error"
                    )
            if name in query_by_name:
                raise ValueError(f"duplicate query fragment for {name}")
            query_by_name[name] = query

    with open(lifecycle_path) as f:
        lifecycle = json.load(f)
    lifecycle_names = [record.get("query") for record in lifecycle]
    if lifecycle_names != expected_names:
        raise ValueError("query lifecycle order does not match the suite")
    if list(query_by_name) != expected_names:
        raise ValueError("query fragment order does not match the suite")
    for record in lifecycle:
        if record.get("topology_stop_success") is not True:
            raise ValueError(f"topology stop was not successful for {record.get('query')}")
        if record.get("restart_success") is not True:
            raise ValueError(f"restart was not successful for {record.get('query')}")
        if record.get("cache_drop_success") is not True:
            raise ValueError(f"cache drop was not successful for {record.get('query')}")
        if record.get("stopped_cache_drop_success") is not True:
            raise ValueError(f"stopped cache drop was not successful for {record.get('query')}")
        if record.get("post_restart_cache_drop_success") is not True:
            raise ValueError(f"post-restart cache drop was not successful for {record.get('query')}")

    out = common or {}
    posture = {
        "name": "true-cold",
        "expected_queries": len(expected_names),
        "completed_queries": len(lifecycle),
        "runs_per_query": out.get("runs"),
        "cold_run": 1,
        "warm_runs": [2, 3],
    }
    if instrumentation:
        posture["query_phase_hooks"] = instrumentation
    if subset:
        posture["name"] = "true-cold-subset"
        out["query_fragment_posture"] = posture
    else:
        out["query_posture"] = posture
    out["query_lifecycle"] = lifecycle
    out["queries"] = [query_by_name[name] for name in expected_names]
    return out


def run_repetitions(
    api_base,
    query,
    times,
    runs,
    eps=1e-6,
    rel_eps=1e-9,
    reject_partial=False,
    extra_params=None,
    auth=None,
    keep_data=False,
):
    latencies = [None] * runs
    data = None
    fingerprint = None
    error = None
    run_errors = []
    for run_idx in range(runs):
        try:
            latency, response = run_once(
                api_base, query, times, extra_params=extra_params, auth=auth
            )
            # Check every run, after its timer has stopped: a server that has
            # died or rejects the query answers fast, and must not count as fast.
            response_data = prom_io.extract_data_from_http_api_response(
                response, reject_partial=reject_partial
            )
            latencies[run_idx] = latency
            if run_idx == 0:
                fingerprint = fingerprint_data(response_data, eps, rel_eps)
                if keep_data:
                    data = response_data
            # Two parsed answers of a large query may not fit in memory.
            del response, response_data
        except Exception as exc:
            message = str(exc)
            if error is None:
                error = message
            run_errors.append({"run": run_idx + 1, "error": message})
    return latencies, data, fingerprint, error, run_errors


def log_query_completion(backend, index, total, name, error, now=None):
    timestamp = time.strftime(
        "%Y-%m-%dT%H:%M:%SZ",
        time.gmtime(time.time() if now is None else now),
    )
    status = "error" if error else "ok"
    print(
        f"[{timestamp}] [{backend}] query complete index={index}/{total} "
        f"name={name} status={status}",
        file=sys.stderr,
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--api-base", required=True, help="e.g. http://host:port/api/v1")
    ap.add_argument("--queries", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--time-shift", type=int, default=0, help="seconds added to query eval times")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--backend", default="unknown")
    ap.add_argument("--machine", default="local")
    ap.add_argument("--progress-index", type=int)
    ap.add_argument("--progress-total", type=int)
    ap.add_argument("--out", help="path to write results JSON (default mode)")
    ap.add_argument("--list-names", action="store_true", help="print query names in suite order")
    ap.add_argument(
        "--merge-fragment",
        action="append",
        default=[],
        metavar="PATH",
        help="merge a one-query result fragment (repeat in suite order)",
    )
    ap.add_argument("--lifecycle", help="lifecycle JSON used with --merge-fragment")
    ap.add_argument(
        "--instrumentation",
        help="optional query-phase hook provenance JSON merged into query posture",
    )
    ap.add_argument(
        "--merge-subset",
        action="store_true",
        help="merge selected true-cold fragments without labeling a full-suite result",
    )
    ap.add_argument("--validate-only", action="store_true")
    ap.add_argument(
        "--strict",
        action="store_true",
        help="in --validate-only, exit non-zero if any query errors (default: "
        "compat mode -- record per-query outcomes and exit 0)",
    )
    ap.add_argument(
        "--store-full-data",
        action="store_true",
        help="embed full PromQL data blobs (debug / small runs only)",
    )
    ap.add_argument("--eps", type=float, default=1e-6)
    ap.add_argument("--eps-rel", type=float, default=1e-9)
    ap.add_argument(
        "--only",
        action="append",
        metavar="NAME",
        help="run only the named query (repeatable); the output JSON then "
        "holds just those queries and must be merged into the full result",
    )
    ap.add_argument("--http-user", default="", help="HTTP Basic user (default: BENCH_HTTP_USER)")
    ap.add_argument("--http-password", default="", help="HTTP Basic password (default: BENCH_HTTP_PASSWORD)")
    ap.add_argument(
        "--reject-partial",
        action="store_true",
        help="treat Prometheus-compatible isPartial=true as a query error",
    )
    ap.add_argument(
        "--param",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="extra query-string parameter (repeatable), e.g. database=prometheus",
    )
    args = ap.parse_args()
    if (args.progress_index is None) != (args.progress_total is None):
        ap.error("--progress-index and --progress-total must be used together")
    if args.progress_index is not None and not (
        1 <= args.progress_index <= args.progress_total
    ):
        ap.error("--progress-index must be between 1 and --progress-total")
    extra_params = {}
    for item in args.param:
        if "=" not in item:
            ap.error(f"--param requires KEY=VALUE, got {item!r}")
        key, value = item.split("=", 1)
        extra_params[key] = value
    http_auth = None
    if args.http_user:
        http_auth = (args.http_user, args.http_password)

    if args.http_user:
        os.environ["BENCH_HTTP_USER"] = args.http_user
    if args.http_password:
        os.environ["BENCH_HTTP_PASSWORD"] = args.http_password

    with open(args.manifest) as f:
        manifest = json.load(f)
    start_unix = manifest["start_unix"]
    window_s = manifest.get("window_seconds")
    if window_s is None:
        window_s = (manifest["num_steps"] - 1) * manifest["step_seconds"]
    queries = parse_queries(args.queries)
    if args.only:
        wanted = list(dict.fromkeys(args.only))
        try:
            queries = select_queries(queries, wanted)
        except ValueError as exc:
            raise SystemExit(str(exc).replace("unknown query name(s)", "unknown query name(s) in --only")) from exc
    expected_names = [q["name"] for q in queries]
    if args.list_names:
        for name in expected_names:
            print(name)
        return
    if args.merge_fragment:
        if not args.lifecycle or not args.out:
            ap.error("--merge-fragment requires --lifecycle and --out")
        try:
            instrumentation = None
            if args.instrumentation:
                with open(args.instrumentation) as f:
                    instrumentation = json.load(f)
            out = merge_fragments(
                args.merge_fragment,
                args.lifecycle,
                expected_names,
                subset=args.merge_subset,
                instrumentation=instrumentation,
            )
        except ValueError as exc:
            raise SystemExit(f"cannot label query result true-cold: {exc}") from exc
        with open(args.out, "w") as f:
            json.dump(out, f, indent=2, sort_keys=True)
            f.write("\n")
        return
    api_base = args.api_base.rstrip("/")

    if args.validate_only:
        errors = []
        for query_index, q in enumerate(queries, 1):
            validation_error = None
            try:
                times = absolute_times(q, start_unix, args.time_shift, window_s)
                _, resp = run_once(
                    api_base, q, times, extra_params=extra_params, auth=http_auth
                )
                prom_io.extract_data_from_http_api_response(
                    resp, reject_partial=args.reject_partial
                )
            except Exception as e:
                validation_error = str(e)
                errors.append((q.get("name"), validation_error))
            log_query_completion(
                args.backend,
                args.progress_index or query_index,
                args.progress_total or len(queries),
                q["name"],
                validation_error,
            )
        ok = len(queries) - len(errors)
        if errors:
            label = "VALIDATION FAILED" if args.strict else "compat: queries with errors"
            print(f"[{args.backend}] {label} ({ok}/{len(queries)} ok, {len(errors)} errored):", file=sys.stderr)
            for name, err in errors:
                print(f"  - {name}: {err}", file=sys.stderr)
            if args.strict:
                sys.exit(1)
            return
        print(f"[{args.backend}] validation OK: all {len(queries)} queries returned success", file=sys.stderr)
        return

    results = []
    for query_index, q in enumerate(queries, 1):
        times = absolute_times(q, start_unix, args.time_shift, window_s)
        latencies, data, fp, error, run_errors = run_repetitions(
            api_base,
            q,
            times,
            args.runs,
            args.eps,
            args.eps_rel,
            reject_partial=args.reject_partial,
            extra_params=extra_params,
            auth=http_auth,
            keep_data=args.store_full_data,
        )
        triple = "[" + ", ".join("null" if l is None else f"{l:.4f}" for l in latencies) + "],"
        print(f"{triple}  -- {q['name']}")
        entry = {
            "name": q["name"],
            "type": q["type"],
            "source": q.get("source"),
            "horizon": q.get("horizon"),
            "times": times,
            "latencies": latencies,
            "min_latency": min((latency for latency in latencies if latency is not None), default=None),
            "data_fingerprint": fp,
            "error": error,
            "run_errors": run_errors,
        }
        if args.store_full_data:
            entry["data"] = data
        results.append(entry)
        log_query_completion(
            args.backend,
            args.progress_index or query_index,
            args.progress_total or len(queries),
            q["name"],
            error,
        )

    out = {
        "backend": args.backend,
        "machine": args.machine,
        "api_base": api_base,
        "time_shift": args.time_shift,
        "runs": args.runs,
        "queries": results,
    }
    if args.out:
        with open(args.out, "w") as f:
            json.dump(out, f, indent=2, sort_keys=True)
            f.write("\n")
        print(f"[{args.backend}] wrote {args.out}", file=sys.stderr)


if __name__ == "__main__":
    main()
