#!/usr/bin/env bash
# Elasticsearch ingest tuning sweep: run load-only points across arbitrary
# combinations of the ES adapter's tuning knobs, recording samples/sec plus
# server-side telemetry (GC, write-pool rejections, indexing pressure,
# merges/segments) per point.
#
# Usage:
#   tools/sweep_es.sh '<label>:<ENV=V> <ENV=V> ...' ['<label>:<...>' ...]
#
# Example:
#   tools/sweep_es.sh \
#     'baseline:BENCH_LOAD_CONNECTIONS=8' \
#     'c16-k4-cap64:BENCH_LOAD_CONNECTIONS=16 BENCH_ES_REQ_CHUNKS=4 BENCH_ES_PROTOBUF_CAP=64mb BENCH_ES_PRESSURE_LIMIT=10%'
#
# Env knobs:
#   BENCH_SWEEP_DAYS     dataset window in days (default 0.5)
#   BENCH_SCALE          dataset scale (default 64)
#   BENCH_STEP           sample step seconds (default 15)
#   BENCH_SWEEP_MEM_MB   MemAvailable floor before a point is killed (default 1536)
#   BENCH_SWEEP_TIMEOUT  per-point timeout seconds (default 3600)
set -uo pipefail

TDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$TDIR/.." && pwd)"
# shellcheck source=../lib/bench_common.sh
source "$ROOT/lib/bench_common.sh"

[[ $# -ge 1 ]] || { echo "usage: sweep_es.sh '<label>:<ENV=V> ...' [...]" >&2; exit 2; }

DAYS="${BENCH_SWEEP_DAYS:-0.5}"
SCALE="${BENCH_SCALE:-64}"
STEP="${BENCH_STEP:-15}"
MEM_FLOOR_MB="${BENCH_SWEEP_MEM_MB:-1536}"
POINT_TIMEOUT="${BENCH_SWEEP_TIMEOUT:-3600}"
PORT="${BENCH_ES_PORT:-19200}"

DS="$ROOT/dataset-sweep"
OUT_DIR="$ROOT/sweep-results"
mkdir -p "$OUT_DIR"

sweep_cleanup() {
  local pid
  pid="$(ss -ltnp "( sport = :$PORT )" 2>/dev/null | grep -oP 'pid=\K[0-9]+' | head -1)"
  if [[ -n "$pid" ]]; then
    kill "$pid" 2>/dev/null || true
    for _ in $(seq 1 60); do kill -0 "$pid" 2>/dev/null || break; sleep 1; done
    kill -9 "$pid" 2>/dev/null || true
  fi
  # A SIGKILLed server can linger holding the port; wait it out.
  for _ in $(seq 1 180); do
    pid="$(ss -ltnp "( sport = :$PORT )" 2>/dev/null | grep -oP 'pid=\K[0-9]+' | head -1)"
    [[ -z "$pid" ]] && break
    kill -9 "$pid" 2>/dev/null || true
    sleep 1
  done
  rm -rf /tmp/timeseries-es.* /var/tmp/timeseries/timeseries-es.* 2>/dev/null || true
}

if [[ ! -f "$DS/manifest.json" ]] \
   || [[ "$(python3 -c "import json;m=json.load(open('$DS/manifest.json'));print(m.get('scale'),m.get('step_seconds'))" 2>/dev/null)" != "$SCALE $STEP" ]] \
   || [[ "$(python3 -c "import json;print(abs(json.load(open('$DS/manifest.json')).get('days',0)-$DAYS)<0.02)" 2>/dev/null)" != "True" ]]; then
  echo "[sweep-es] generating sweep dataset (scale=$SCALE days=$DAYS step=$STEP)" >&2
  python3 "$ROOT/generate.py" --scale "$SCALE" --days "$DAYS" --step "$STEP" --out-dir "$DS" >&2
fi

END_UNIX="$(python3 -c "import json;print(json.load(open('$DS/manifest.json'))['end_unix'])")"
TOTAL="$(python3 -c "import json;print(json.load(open('$DS/manifest.json'))['total_samples'])")"
echo "[sweep-es] total_samples=$TOTAL points=$#" >&2

SUMMARY="$OUT_DIR/elasticsearch.sweep.tsv"
touch "$SUMMARY"

stats_url="http://127.0.0.1:$PORT/_nodes/stats/jvm,thread_pool,indices,indexing_pressure"

for point in "$@"; do
  label="${point%%:*}"
  envlist="${point#*:}"
  sweep_cleanup
  SHIFT_S=$(( $(date +%s) - 300 - END_UNIX ))
  POINT_JSON="$OUT_DIR/es.$label.json"
  POINT_LOG="$OUT_DIR/es.$label.log"
  STATS_FIRST="$OUT_DIR/es.$label.stats-first.json"
  STATS_LAST="$OUT_DIR/es.$label.stats-last.json"
  rm -f "$STATS_FIRST" "$STATS_LAST"
  echo "[sweep-es] point $label: $envlist (shift=${SHIFT_S}s)" >&2

  env $envlist \
    BENCH_LOAD_ONLY=1 \
    BENCH_DATASET_DIR="$DS" \
    BENCH_TIME_SHIFT_S="$SHIFT_S" \
    timeout "$POINT_TIMEOUT" "$ROOT/elasticsearch/benchmark.sh" > "$POINT_JSON" 2> "$POINT_LOG" &
  pid=$!

  status="ok"
  while kill -0 "$pid" 2>/dev/null; do
    avail_mb="$(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo)"
    if (( avail_mb < MEM_FLOOR_MB )); then
      echo "[sweep-es] $label THRASH: MemAvailable=${avail_mb}MB; killing point" >&2
      status="thrash"
      pkill -9 -P "$pid" 2>/dev/null || true
      kill -9 "$pid" 2>/dev/null || true
      sweep_cleanup
      break
    fi
    if snap="$(curl -s -m 3 "$stats_url" 2>/dev/null)" && [[ -n "$snap" ]]; then
      [[ -f "$STATS_FIRST" ]] || printf '%s' "$snap" > "$STATS_FIRST"
      printf '%s' "$snap" > "$STATS_LAST.tmp" && mv "$STATS_LAST.tmp" "$STATS_LAST"
    fi
    sleep 5
  done
  wait "$pid" 2>/dev/null
  rc=$?
  if snap="$(curl -s -m 10 "$stats_url" 2>/dev/null)" && [[ -n "$snap" ]]; then
    printf '%s' "$snap" > "$STATS_LAST.tmp" && mv "$STATS_LAST.tmp" "$STATS_LAST"
  fi
  if [[ "$status" == "ok" && "$rc" == "124" ]]; then status="timeout"; fi
  if [[ "$status" == "ok" && "$rc" != "0" ]]; then status="error($rc)"; fi

  rate="" ; load_s="" ; telem=""
  if [[ "$status" == "ok" ]]; then
    read -r rate load_s < <(python3 - "$POINT_JSON" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1]))
    print(f"{d['samples_per_sec']:.0f} {d['load_time_s']:.1f}")
except Exception:
    print(" ")
PY
) || true
    [[ -z "$rate" ]] && status="parse-error"
  fi
  retries="$(grep -c 'retrying remote-write' "$POINT_LOG" 2>/dev/null)"
  retries="${retries:-0}"
  if [[ -f "$STATS_FIRST" && -f "$STATS_LAST" ]]; then
    telem="$(python3 - "$STATS_FIRST" "$STATS_LAST" <<'PY'
import json, sys
def node(p):
    d = json.load(open(p))
    return next(iter(d["nodes"].values()))
try:
    a, b = node(sys.argv[1]), node(sys.argv[2])
    def gc(n, coll):
        return n["jvm"]["gc"]["collectors"].get(coll, {})
    young = gc(b, "young").get("collection_time_in_millis", 0) - gc(a, "young").get("collection_time_in_millis", 0)
    old = gc(b, "old").get("collection_count", 0) - gc(a, "old").get("collection_count", 0)
    wp_b = b["thread_pool"].get("write", {})
    wp_a = a["thread_pool"].get("write", {})
    rej = wp_b.get("rejected", 0) - wp_a.get("rejected", 0)
    ipm = b.get("indexing_pressure", {}).get("memory", {})
    ip_rej = (ipm.get("total", {}).get("coordinating_rejections", 0)
              - a.get("indexing_pressure", {}).get("memory", {}).get("total", {}).get("coordinating_rejections", 0))
    merges_ms = (b["indices"]["merges"]["total_time_in_millis"]
                 - a["indices"]["merges"]["total_time_in_millis"])
    segs = b["indices"]["segments"]["count"]
    print(f"gc_young_s={young/1000:.0f} gc_old_n={old} write_rej={rej} "
          f"ip_rej={ip_rej} merge_s={merges_ms/1000:.0f} segs={segs}")
except Exception as e:
    print(f"telem-error:{e}")
PY
)"
  fi
  echo -e "$label\t$status\t${rate:-}\t${load_s:-}\tretries=$retries\t$telem\t$envlist" | tee -a "$SUMMARY"
done

sweep_cleanup
echo "[sweep-es] done; summary:" >&2
column -t -s $'\t' "$SUMMARY" >&2
