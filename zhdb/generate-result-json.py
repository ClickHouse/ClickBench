#!/usr/bin/env python3
"""Turn a ClickBench driver log into the results JSON accepted by ClickBench.

Usage:
    ./generate-result-json.py --log benchmark.log --date 20261212 \
        --machine c8g.4xlarge --out results/20261212/c8g.4xlarge.json

The driver emits `Load time:`, `Data size:`, `Concurrent QPS:` and 43 lines of
the form `[t1,t2,t3],` (cold, hot, hot). This script validates the shape and
writes the JSON described in the ClickBench contribution rules.
"""
import argparse
import json
import re
import sys
from pathlib import Path

ARROW = re.compile(r"^\[([^\]]*)\],?\s*$")


def parse_log(path):
    load_time = None
    data_size = None
    startup_time = None
    qps = None
    qps_error = None
    result = []
    for raw in Path(path).read_text(errors="replace").splitlines():
        line = raw.strip()
        if line.startswith("Load time:"):
            load_time = float(line.split(":", 1)[1].strip())
        elif line.startswith("Startup time:"):
            value = line.split(":", 1)[1].strip()
            startup_time = None if value == "null" else float(value)
        elif line.startswith("Data size:"):
            value = line.split(":", 1)[1].strip()
            # data-size may be followed by extra words on some drivers.
            data_size = int(value.split()[0])
        elif line.startswith("Concurrent QPS:"):
            value = line.split(":", 1)[1].strip()
            qps = None if value == "null" else float(value)
        elif line.startswith("Concurrent error ratio:"):
            value = line.split(":", 1)[1].strip()
            qps_error = None if value == "null" else float(value)
        else:
            m = ARROW.match(line)
            if m:
                cells = [c.strip() for c in m.group(1).split(",")]
                if len(cells) != 3:
                    raise SystemExit(f"expected 3 timings, got {len(cells)}: {line!r}")
                result.append([None if c == "null" else float(c) for c in cells])

    if load_time is None:
        raise SystemExit("no 'Load time:' line in the log")
    if data_size is None:
        raise SystemExit("no 'Data size:' line in the log")
    if len(result) != 43:
        raise SystemExit(f"expected 43 query rows, got {len(result)}")
    return load_time, data_size, startup_time, qps, qps_error, result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", required=True)
    ap.add_argument("--date", required=True, help="UTC date of the run, YYYYMMDD")
    ap.add_argument("--machine", required=True, help="e.g. c8g.4xlarge")
    ap.add_argument("--system", default="zhdb")
    ap.add_argument("--out", required=True)
    ap.add_argument("--load-time", type=float, default=None,
                    help="override the load time when reusing a built snapshot")
    ap.add_argument("--cluster-size", type=int, default=1)
    ap.add_argument("--tuned", default="no")
    args = ap.parse_args()

    load_time, data_size, startup_time, qps, qps_error, result = parse_log(args.log)
    if args.load_time is not None:
        load_time = args.load_time

    template = Path(__file__).with_name("template.json")
    tags = ["Zig", "column-oriented", "PostgreSQL"]
    if template.exists():
        tags = json.loads(template.read_text()).get("tags", tags)

    doc = {
        "system": args.system,
        "date": f"{args.date[:4]}-{args.date[4:6]}-{args.date[6:]}",
        "machine": args.machine,
        "cluster_size": args.cluster_size,
        "proprietary": "no",
        "hardware": "cpu",
        "tuned": args.tuned,
        "tags": tags,
        "load_time": load_time,
        "data_size": data_size,
        "concurrent_qps": qps,
        "concurrent_error_ratio": qps_error,
        "result": result,
    }
    if startup_time is not None:
        doc["startup_time"] = startup_time

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=2) + "\n")

    cold = sum(r[0] for r in result if r[0] is not None)
    hot = sum(min(r[1], r[2]) for r in result if r[1] is not None and r[2] is not None)
    print(f"wrote {out}")
    print(f"load_time={load_time:.3f}s data_size={data_size} concurrent_qps={qps}")
    print(f"cold_total={cold:.3f}s hot_total={hot:.3f}s rows={len(result)}")


if __name__ == "__main__":
    sys.exit(main())
