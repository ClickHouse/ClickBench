"""Build victoriametrics-cluster result JSON fields."""

from __future__ import annotations

import json

from lib.host_hardware import attach_host

DEFAULT_BACKEND = "victoriametrics-cluster"


def load_storage_bytes(path):
    """Return (total_bytes, per-node detail list).

    File format: list of objects with id, path, bytes, and optional host.
    """
    if not path:
        return None, []
    with open(path) as fh:
        data = json.load(fh)
    if isinstance(data, dict):
        nodes = data.get("nodes") or data.get("storage") or []
        if isinstance(data, dict) and not nodes:
            nodes = [
                {"id": key, **(value if isinstance(value, dict) else {"bytes": value})}
                for key, value in data.items()
                if key not in ("total", "note")
            ]
    else:
        nodes = data
    detail = []
    total = 0
    for node in nodes:
        nbytes = int(node.get("bytes") or 0)
        total += nbytes
        entry = {
            "id": node.get("id") or node.get("host") or node.get("path"),
            "path": node.get("path"),
            "bytes": nbytes,
        }
        if node.get("host"):
            entry["host"] = node["host"]
        if node.get("volume_bytes") is not None:
            entry["volume_bytes"] = int(node["volume_bytes"])
        if node.get("free_bytes") is not None:
            entry["free_bytes"] = int(node["free_bytes"])
        detail.append(entry)
    return total, detail


def build_result(
    *,
    load,
    queries,
    machine,
    manifest,
    version,
    binary_source,
    run_date,
    data_size_bytes,
    data_size_detail,
    settle,
    time_shift_s=None,
    backend=DEFAULT_BACKEND,
):
    logical = int(load["total_samples"])
    res = {
        "backend": backend,
        "date": run_date,
        "version": version,
        "binary_source": binary_source,
        "machine": machine,
        "scale": manifest.get("scale"),
        "scale_size": manifest.get("scale_size"),
        "days": manifest.get("days"),
        "total_samples": logical,
        "load_time_s": load["load_time_s"],
        "samples_per_sec": load["samples_per_sec"],
        "loader": load,
        "data_size_bytes": int(data_size_bytes or 0),
        "data_size_detail": data_size_detail,
        "settle": settle,
        "storage_accounting": "vm_data_dir",
        "time_shift_s": queries.get("time_shift") if time_shift_s is None else time_shift_s,
        "queries": queries["queries"],
    }
    if queries.get("query_posture") is not None:
        res["query_posture"] = queries["query_posture"]
    if queries.get("query_lifecycle") is not None:
        res["query_lifecycle"] = queries["query_lifecycle"]
    attach_host(res)
    return res
