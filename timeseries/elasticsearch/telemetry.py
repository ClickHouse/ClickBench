#!/usr/bin/env python3
"""Collect Elasticsearch and host snapshots for timeseries result JSON."""

from __future__ import annotations

import json
import os
import urllib.request


def host_snapshot() -> dict:
    stat = {}
    try:
        with open("/proc/stat") as f:
            cpu = f.readline().split()
        # user nice system idle iowait irq softirq steal
        if cpu and cpu[0] == "cpu" and len(cpu) >= 6:
            fields = [int(x) for x in cpu[1:8]]
            labels = ["user", "nice", "system", "idle", "iowait", "irq", "softirq"]
            stat = dict(zip(labels, fields))
            total = sum(fields)
            stat["total"] = total
    except OSError:
        pass
    mem = {}
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith(("MemTotal:", "MemAvailable:", "Cached:", "Buffers:")):
                    k, v, *_ = line.split()
                    mem[k.rstrip(":")] = int(v)
    except OSError:
        pass
    return {"cpu": stat, "meminfo_kb": mem}


def _http_json(url: str) -> dict:
    try:
        with urllib.request.urlopen(url, timeout=30) as resp:
            return json.loads(resp.read() or b"{}")
    except Exception as e:
        return {"error": str(e)}


def es_snapshot(base: str) -> dict:
    base = base.rstrip("/")
    return {
        "nodes": _http_json(base + "/_nodes/stats/os,jvm,thread_pool,indices,fs,indexing_pressure"),
        "cluster_health": _http_json(base + "/_cluster/health"),
    }


def index_snapshot(base: str, ds: str) -> dict:
    base = base.rstrip("/")
    return {
        "data_stream": _http_json(base + "/_data_stream/" + ds),
        "settings": _http_json(base + "/" + ds + "/_settings?flat_settings=true&include_defaults=true"),
        "stats": _http_json(base + "/" + ds + "/_stats/docs,store,segments,indexing,merges"),
        "template": _http_json(base + "/_index_template/clockbench-bench-prometheus"),
    }


def _node(nodes_doc: dict) -> dict:
    nodes = (nodes_doc or {}).get("nodes") or {}
    if not nodes:
        return {}
    return next(iter(nodes.values()))


def _num(d: dict, *path, default=0):
    cur = d
    for p in path:
        if not isinstance(cur, dict) or p not in cur:
            return default
        cur = cur[p]
    try:
        return int(cur)
    except (TypeError, ValueError):
        return default


def dimensions_routing(settings_doc: dict) -> dict:
    indices = (settings_doc or {}).get("indices") or {}
    out = []
    for name, body in indices.items():
        settings = (body or {}).get("settings") or {}
        defaults = (body or {}).get("defaults") or {}
        merged = {**defaults, **settings}
        out.append(
            {
                "index": name,
                "mode": merged.get("index.mode"),
                "routing_path": merged.get("index.routing_path"),
                "time_series_start": merged.get("index.time_series.start_time"),
                "time_series_end": merged.get("index.time_series.end_time"),
                "number_of_shards": merged.get("index.number_of_shards"),
                "protobuf_cap": merged.get("http.max_protobuf_content_length"),
            }
        )
    return {"backing_indices": out}


def failure_store_docs(ds_doc: dict) -> int:
    streams = (ds_doc or {}).get("data_streams") or []
    total = 0
    for s in streams:
        fs = s.get("failure_store") or {}
        stats = fs.get("stats") or fs
        if isinstance(stats, dict):
            total += int(stats.get("document_count") or stats.get("count") or 0)
    return total


def cpu_delta(before: dict, after: dict) -> dict:
    b = (before or {}).get("cpu") or {}
    a = (after or {}).get("cpu") or {}
    dt = int(a.get("total") or 0) - int(b.get("total") or 0)
    if dt <= 0:
        return {"delta_total": dt}
    def frac(key):
        return (int(a.get(key) or 0) - int(b.get(key) or 0)) / dt
    return {
        "delta_total": dt,
        "user": frac("user"),
        "system": frac("system"),
        "idle": frac("idle"),
        "iowait": frac("iowait"),
    }


def es_delta(before: dict, after: dict) -> dict:
    bn = _node((before or {}).get("nodes") or {})
    an = _node((after or {}).get("nodes") or {})
    def gc(node, coll, field):
        return _num(
            node, "jvm", "gc", "collectors", coll, field
        )
    wp_a = (an.get("thread_pool") or {}).get("write") or {}
    wp_b = (bn.get("thread_pool") or {}).get("write") or {}
    ip_a = ((an.get("indexing_pressure") or {}).get("memory") or {})
    ip_b = ((bn.get("indexing_pressure") or {}).get("memory") or {})
    idx_a = an.get("indices") or {}
    idx_b = bn.get("indices") or {}
    merges_a = (idx_a.get("merges") or {})
    merges_b = (idx_b.get("merges") or {})
    return {
        "gc_young_time_ms": gc(an, "young", "collection_time_in_millis")
        - gc(bn, "young", "collection_time_in_millis"),
        "gc_young_count": gc(an, "young", "collection_count")
        - gc(bn, "young", "collection_count"),
        "gc_old_time_ms": gc(an, "old", "collection_time_in_millis")
        - gc(bn, "old", "collection_time_in_millis"),
        "gc_old_count": gc(an, "old", "collection_count")
        - gc(bn, "old", "collection_count"),
        "heap_used_bytes": _num(an, "jvm", "mem", "heap_used_in_bytes"),
        "heap_max_bytes": _num(an, "jvm", "mem", "heap_max_in_bytes"),
        "write_completed": int(wp_a.get("completed") or 0) - int(wp_b.get("completed") or 0),
        "write_rejected": int(wp_a.get("rejected") or 0) - int(wp_b.get("rejected") or 0),
        "write_queue": int(wp_a.get("queue") or 0),
        "write_active": int(wp_a.get("active") or 0),
        "indexing_pressure_coordinating_rejections": (
            _num(ip_a, "total", "coordinating_rejections")
            - _num(ip_b, "total", "coordinating_rejections")
        ),
        "indexing_pressure_primary_rejections": (
            _num(ip_a, "total", "primary_rejections")
            - _num(ip_b, "total", "primary_rejections")
        ),
        "indexing_pressure_current_bytes": _num(
            ip_a, "current", "combined_coordinating_and_primary_in_bytes"
        ),
        "indexing_pressure_limit_bytes": _num(ip_a, "limit_in_bytes"),
        "indexing_pressure_total_primary_bytes": _num(
            ip_a, "total", "primary_in_bytes"
        ),
        "merge_time_ms": int(merges_a.get("total_time_in_millis") or 0)
        - int(merges_b.get("total_time_in_millis") or 0),
        "merge_throttled_ms": int(merges_a.get("total_throttled_time_in_millis") or 0)
        - int(merges_b.get("total_throttled_time_in_millis") or 0),
        "segments": _num(idx_a, "segments", "count"),
    }


def write_json(path: str, obj: dict) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as f:
        json.dump(obj, f)
        f.write("\n")


def main(argv=None) -> int:
    import sys

    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) < 2:
        print(
            "usage: telemetry.py host PATH | es BASE PATH | index BASE DS PATH",
            file=sys.stderr,
        )
        return 2
    cmd = args[0]
    if cmd == "host" and len(args) == 2:
        write_json(args[1], host_snapshot())
        return 0
    if cmd == "es" and len(args) == 3:
        write_json(args[2], es_snapshot(args[1]))
        return 0
    if cmd == "index" and len(args) == 4:
        write_json(args[3], index_snapshot(args[1], args[2]))
        return 0
    print("usage: telemetry.py host|es|index ...", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
