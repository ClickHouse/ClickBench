#!/usr/bin/env bash
# Load-throughput parallelism sweep for one system.
#
# Runs the system's adapter in BENCH_LOAD_ONLY mode across a ladder of
# connection counts against a medium manifest-only dataset (same series
# cardinality as the full run, shorter window), recording samples/sec per
# point. A memory guard kills a point that drives the host into thrash
# (MemAvailable below a floor) and records it as "thrash" instead of
# wedging the box.
#
# Usage: tools/sweep_load.sh <system> <conns> [<conns> ...]
#
# Env knobs:
#   BENCH_SWEEP_DAYS     window length in days for the sweep dataset (default 2)
#   BENCH_SCALE          dataset scale (default 64, the canonical recorded-run scale)
#   BENCH_STEP           sample step seconds (default 15)
#   BENCH_SWEEP_MEM_MB   MemAvailable floor in MB before a point is killed (default 1536)
#   BENCH_SWEEP_TIMEOUT  per-point timeout seconds (default 2400)
#   BENCH_CH_BINARY      passed through to the clickhouse-* adapters
set -uo pipefail

TDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$TDIR/.." && pwd)"
# shellcheck source=../lib/bench_common.sh
source "$ROOT/lib/bench_common.sh"

SYSTEM="${1:?usage: sweep_load.sh <system> <conns>...}"
shift
[[ $# -ge 1 ]] || { echo "usage: sweep_load.sh <system> <conns>..." >&2; exit 2; }
CONNS_LIST=("$@")

DAYS="${BENCH_SWEEP_DAYS:-2}"
SCALE="${BENCH_SCALE:-64}"
STEP="${BENCH_STEP:-15}"
MEM_FLOOR_MB="${BENCH_SWEEP_MEM_MB:-1536}"
POINT_TIMEOUT="${BENCH_SWEEP_TIMEOUT:-2400}"

DS="$ROOT/dataset-sweep"
OUT_DIR="$ROOT/sweep-results"
mkdir -p "$OUT_DIR"

sweep_cleanup() {
  # Kill anything still listening on the bench ports and wipe temp dirs so
  # every point starts from a fresh server + empty store.
  local port pid
  for port in "$BENCH_PROM_PORT" "$BENCH_MIMIR_PORT" "$BENCH_VM_PORT" "$BENCH_CH_HTTP_PORT" "$BENCH_ES_PORT" 19000; do
    pid="$(ss -ltnp "( sport = :$port )" 2>/dev/null | grep -oP 'pid=\K[0-9]+' | head -1)"
    if [[ -n "$pid" ]]; then
      kill "$pid" 2>/dev/null || true
      for _ in $(seq 1 20); do kill -0 "$pid" 2>/dev/null || break; sleep 1; done
      kill -9 "$pid" 2>/dev/null || true
    fi
    # A SIGKILLed server can linger in D-state for minutes while the kernel
    # reclaims a thrashed heap; the next point's preflight fails if the port is
    # still occupied. Wait for the listener to actually disappear.
    for _ in $(seq 1 180); do
      pid="$(ss -ltnp "( sport = :$port )" 2>/dev/null | grep -oP 'pid=\K[0-9]+' | head -1)"
      [[ -z "$pid" ]] && break
      kill -9 "$pid" 2>/dev/null || true
      sleep 1
    done
  done
  rm -rf /tmp/timeseries-* /var/tmp/timeseries/timeseries-* 2>/dev/null || true
}

echo "[sweep] generating sweep dataset (scale=$SCALE days=$DAYS step=$STEP)" >&2
python3 "$ROOT/generate.py" --scale "$SCALE" --days "$DAYS" --step "$STEP" --out-dir "$DS" >&2

END_UNIX="$(python3 -c "import json;print(json.load(open('$DS/manifest.json'))['end_unix'])")"
TOTAL="$(python3 -c "import json;print(json.load(open('$DS/manifest.json'))['total_samples'])")"
echo "[sweep] system=$SYSTEM total_samples=$TOTAL points=${CONNS_LIST[*]}" >&2

SUMMARY="$OUT_DIR/$SYSTEM.summary.tsv"
: > "$SUMMARY"

for c in "${CONNS_LIST[@]}"; do
  sweep_cleanup
  SHIFT_S=$(( $(date +%s) - 300 - END_UNIX ))
  POINT_JSON="$OUT_DIR/$SYSTEM.c$c.json"
  POINT_LOG="$OUT_DIR/$SYSTEM.c$c.log"
  echo "[sweep] point conns=$c shift=${SHIFT_S}s" >&2

  BENCH_LOAD_ONLY=1 \
  BENCH_DATASET_DIR="$DS" \
  BENCH_TIME_SHIFT_S="$SHIFT_S" \
  BENCH_LOAD_CONNECTIONS="$c" \
  timeout "$POINT_TIMEOUT" "$ROOT/$SYSTEM/benchmark.sh" > "$POINT_JSON" 2> "$POINT_LOG" &
  pid=$!

  status="ok"
  while kill -0 "$pid" 2>/dev/null; do
    avail_mb="$(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo)"
    if (( avail_mb < MEM_FLOOR_MB )); then
      echo "[sweep] conns=$c THRASH: MemAvailable=${avail_mb}MB < ${MEM_FLOOR_MB}MB; killing point" >&2
      status="thrash"
      # Kill the whole tree: adapter, loader, server.
      pkill -9 -P "$pid" 2>/dev/null || true
      kill -9 "$pid" 2>/dev/null || true
      sweep_cleanup
      break
    fi
    sleep 5
  done
  wait "$pid" 2>/dev/null
  rc=$?
  if [[ "$status" == "ok" && "$rc" == "124" ]]; then status="timeout"; fi
  if [[ "$status" == "ok" && "$rc" != "0" ]]; then status="error($rc)"; fi

  rate="" ; load_s=""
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
  echo -e "$SYSTEM\t$c\t$status\t${rate:-}\t${load_s:-}" | tee -a "$SUMMARY"
done

sweep_cleanup
echo "[sweep] done; summary:" >&2
column -t "$SUMMARY" >&2
