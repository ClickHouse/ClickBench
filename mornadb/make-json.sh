#!/bin/bash
# Turn benchmark.sh's output into results/<YYYYMMDD>/<machine>.json in the
# shape validate-results.py expects: the template's fields, the UTC date,
# load time and data size from the log, and 43 rows of three runs from
# result.csv (the driver writes "<query>,<try>,<seconds|null>").
# Usage: ./make-json.sh <machine> <benchmark log>     e.g. ./make-json.sh c6a.4xlarge log.txt
set -e
machine=${1:?machine, e.g. c6a.4xlarge}
log=${2:?the benchmark.sh output file}
date=$(date -u +%Y-%m-%d)
dir=results/${date//-/}
mkdir -p "$dir"
out=$dir/$machine.json

load_time=$(grep -E '^Load time: ' "$log" | tail -1 | awk '{print $3}')
data_size=$(grep -E '^Data size: ' "$log" | tail -1 | awk '{print $3}')
[ -n "$load_time" ] && [ -n "$data_size" ] || { echo "no 'Load time:' or 'Data size:' line in $log" >&2; exit 1; }
# Lines the driver added in Nov-Dec 2026; "null" when absent or not measured.
field() { v=$(grep -E "^$1: " "$log" | tail -1 | awk -F': ' '{print $2}'); echo "${v:-null}"; }
startup_time=$(field 'Startup time')
concurrent_qps=$(field 'Concurrent QPS')
concurrent_error_ratio=$(field 'Concurrent error ratio')

python3 - "$out" "$machine" "$date" "$load_time" "$data_size" "$concurrent_qps" "$concurrent_error_ratio" "$startup_time" <<'PY'
import csv, json, sys
out, machine, date, load_time, data_size = sys.argv[1:6]
num = lambda v: None if v == "null" else float(v)
concurrent_qps, concurrent_error_ratio, startup_time = (num(v) for v in sys.argv[6:9])
template = json.load(open("template.json"))
runs = {}
for q, t, s in csv.reader(open("result.csv")):
    runs.setdefault(int(q), {})[int(t)] = None if s == "null" else float(s)
if sorted(runs) != list(range(1, 44)):
    sys.exit(f"result.csv has queries {sorted(runs)}, expected 1..43")
result = [[runs[q].get(t) for t in (1, 2, 3)] for q in range(1, 44)]
doc = {
    "system": template["system"], "date": date, "machine": machine, "cluster_size": 1,
    "proprietary": template["proprietary"], "tuned": template["tuned"], "hardware": template["hardware"],
    "tags": template["tags"], "load_time": round(float(load_time), 3), "data_size": int(data_size),
    "concurrent_qps": concurrent_qps, "concurrent_error_ratio": concurrent_error_ratio,
    "startup_time": startup_time, "result": result,
}
json.dump(doc, open(out, "w"), indent=4)
open(out, "a").write("\n")
hot = sum(min(r[1], r[2]) for r in result if r[1] is not None and r[2] is not None)
cold = sum(r[0] for r in result if r[0] is not None)
nulls = sum(1 for r in result for x in r if x is None)
print(f"{out}: load {load_time} s, {int(data_size)/1e9:.1f} GB, cold sum {cold:.2f} s, hot sum {hot:.2f} s, {nulls} nulls")
PY
