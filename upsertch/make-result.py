#!/usr/bin/env python3
"""Convert a complete ClickBench driver log and CSV to its result JSON."""
import csv
import json
import re
import sys
from pathlib import Path

log = Path(sys.argv[1]).read_text()
rows = list(csv.reader(Path(sys.argv[2]).open(newline="")))
if len(rows) != 129:
    raise SystemExit(f"Expected 129 query tries, got {len(rows)}")
result = []
for query in range(1, 44):
    chunk = rows[(query - 1) * 3:query * 3]
    if [(int(r[0]), int(r[1])) for r in chunk] != [(query, i) for i in range(1, 4)]:
        raise SystemExit(f"Unexpected query ordering at {query}")
    if any(r[2] == "null" for r in chunk):
        raise SystemExit(f"Query {query} has failed tries")
    result.append([float(r[2]) for r in chunk])

def metric(label):
    values = re.findall(rf"^{re.escape(label)}:\s*([0-9]+(?:\.[0-9]+)?)\s*$", log, re.M)
    if label == "Data size" and not values:
        values = re.findall(r"^Data size: \[.*<Notice>.*\n([0-9]+)\s*$", log, re.M)
    if len(values) != 1:
        raise SystemExit(f"Expected one {label}, found {len(values)}")
    return float(values[0])

out = {"date": sys.argv[3], "machine": "c6a.4xlarge", "cluster_size": 1,
       "proprietary": "yes", "hardware": "cpu", "tuned": "no",
       "tags": ["C++", "column-oriented", "upsert engine"], "system": "UpsertCH",
       "load_time": metric("Load time"), "data_size": int(metric("Data size")),
       "startup_time": metric("Startup time"), "concurrent_qps": metric("Concurrent QPS"),
       "concurrent_error_ratio": metric("Concurrent error ratio"), "result": result}
json.dump(out, sys.stdout, indent=2)
print()
