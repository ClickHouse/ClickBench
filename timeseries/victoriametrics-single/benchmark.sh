#!/usr/bin/env bash
# VictoriaMetrics single-node adapter (pinned native release binary).
#
# Env knobs:
#   BENCH_VM_VERSION     default 1.159.0
#   BENCH_REMOTE_WRITE_VERSION  1 or 2 (default 1; VictoriaMetrics advertises v1 only)
#   BENCH_VM_PORT        listen port (default 18428)
#   BENCH_TIME_SHIFT_S   shared shift
#   BENCH_MACHINE        results label
#   BENCH_LOAD_ONLY      1 to exit after the timed load (parallelism sweeps)
#   BENCH_SETTLE         0 to skip the post-load settle (force_merge + wait)
#   BENCH_VM_SETTLE_MAX_S  settle wait cap in seconds (default 14400)
#   BENCH_KEEP           1 to keep data dir
#   BENCH_QUERY_ONLY     1 to skip the load and rerun queries against a kept
#                        data dir; requires BENCH_DATA_DIR and the same
#                        BENCH_TIME_SHIFT_S as the original load. Load stats
#                        are reused from the kept run's load.json
#   BENCH_DATA_DIR       kept data dir from a previous BENCH_KEEP=1 run
set -euo pipefail

PDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$PDIR/.." && pwd)"
# shellcheck source=../lib/bench_common.sh
source "$ROOT/lib/bench_common.sh"

DATASET_DIR="${BENCH_DATASET_DIR:-$ROOT/dataset}"
RESULTS_DIR="$(bench_results_dir victoriametrics-single)"
VERSION="${BENCH_VM_VERSION:-1.159.0}"
PORT="${BENCH_VM_PORT:-18428}"
# Full host cores: VictoriaMetrics ingests fastest at high concurrency and its
# memory use stays flat during backfill (it merges to disk continuously).
CONNS="${BENCH_LOAD_CONNECTIONS:-$(bench_host_cpus)}"
SHIFT_S="${BENCH_TIME_SHIFT_S:-0}"
SHIFT_MS=$(( SHIFT_S * 1000 ))
RW_VERSION="$(bench_remote_write_version 1)"
MACHINE="${BENCH_MACHINE:-$(hostname -s 2>/dev/null || echo local)}"

if [[ ! -f "$DATASET_DIR/manifest.json" ]]; then
  echo "ERROR: dataset not found in $DATASET_DIR (run generate.py first)" >&2
  exit 2
fi
bench_assert_no_peers

LINUX_GOARCH="$(bench_linux_arch go)"
BIN_URL="https://github.com/VictoriaMetrics/VictoriaMetrics/releases/download/v$VERSION/victoria-metrics-$LINUX_GOARCH-v$VERSION.tar.gz"
BIN="$(bench_fetch_tarball_binary \
  "$BIN_URL" \
  "victoria-metrics-prod" \
  "victoria-metrics-$VERSION")"

QUERY_ONLY="${BENCH_QUERY_ONLY:-0}"
if [[ "$QUERY_ONLY" == "1" ]]; then
  DATADIR="${BENCH_DATA_DIR:?BENCH_QUERY_ONLY=1 requires BENCH_DATA_DIR (kept data dir from a previous run)}"
  if [[ ! -f "$DATADIR/load.json" ]]; then
    echo "ERROR: $DATADIR has no load.json (not a kept run dir)" >&2
    exit 2
  fi
else
  DATADIR="$(bench_mktemp_data timeseries-vm)"
fi
mkdir -p "$RESULTS_DIR"

SERVER_PID=""
cleanup() {
  local status=$?
  [[ -n "$SERVER_PID" ]] && kill "$SERVER_PID" >/dev/null 2>&1 || true
  [[ -n "$SERVER_PID" ]] && wait "$SERVER_PID" 2>/dev/null || true
  bench_log_failure "$status" "$DATADIR"
  if [[ "${BENCH_KEEP:-0}" == "1" || "$QUERY_ONLY" == "1" ]]; then
    # Query-only reruns never delete the dir: it belongs to the original run.
    echo "[victoriametrics-single] kept data dir: $DATADIR" >&2
  else
    rm -rf "$DATADIR" 2>/dev/null || true
  fi
  return 0
}
trap cleanup EXIT

# Query guards are raised from their defaults for the same reason as
# Prometheus's --query.timeout / --query.max-samples: a 30d selector over this
# dataset touches ~1.1B samples, which trips the default
# -search.maxSamplesPerQuery=1e9 with HTTP 422, and heavy 30d aggregations can
# outlive the default -search.maxQueryDuration=30s. Protective per-query caps
# that would refuse an otherwise-answerable query are raised so the cost shows
# up as latency, not as an error (see FAIRNESS.md).
#
# XL/XXL datasets are ~3x/6x the L sample count (higher scale and denser step),
# so the L-tuned 5e9 cap rejects the class-C 30d scans with HTTP 422. Scale the
# cap with size; BENCH_VM_MAX_SAMPLES_PER_QUERY overrides.
SIZE_LETTER="${BENCH_SIZE:-${BENCH_SIZE_PATH:-}}"
if [[ -z "$SIZE_LETTER" && -f "$DATASET_DIR/manifest.json" ]]; then
  SIZE_LETTER="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("scale_size") or "")' "$DATASET_DIR/manifest.json")"
fi
case "${SIZE_LETTER^^}" in
  XXL) MAX_SAMPLES_DEFAULT=50000000000 ;;
  XL)  MAX_SAMPLES_DEFAULT=20000000000 ;;
  *)   MAX_SAMPLES_DEFAULT=5000000000 ;;
esac
MAX_SAMPLES="${BENCH_VM_MAX_SAMPLES_PER_QUERY:-$MAX_SAMPLES_DEFAULT}"
VM_SEARCH_WORKERS_ARGS=()
if [[ "${SIZE_LETTER^^}" == "XXL" ]]; then
  VM_SEARCH_WORKERS_ARGS+=(-search.maxWorkersPerQuery=64)
fi
VM_MEM_ARGS=()
[[ -n "${BENCH_VM_MEMORY_ALLOWED_PERCENT:-}" ]] && \
  VM_MEM_ARGS+=(-memory.allowedPercent="$BENCH_VM_MEMORY_ALLOWED_PERCENT")

stop_victoriametrics() {
  local pid="$SERVER_PID"
  [[ -n "$pid" ]] || { echo "ERROR: VictoriaMetrics PID is empty" >&2; return 1; }
  kill -0 "$pid" 2>/dev/null || {
    bench_note_topology_death VictoriaMetrics
    wait "$pid" 2>/dev/null || true
    SERVER_PID=""
    return 0
  }
  kill "$pid" || return 1
  for _ in $(seq 1 240); do
    if ! kill -0 "$pid" 2>/dev/null; then
      wait "$pid" 2>/dev/null || true
      SERVER_PID=""
      return 0
    fi
    sleep 0.5
  done
  echo "ERROR: VictoriaMetrics did not stop" >&2
  return 1
}

start_victoriametrics() {
  local ready=0 code
  echo "[victoriametrics-single] starting victoria-metrics $VERSION (native, whole machine, maxSamplesPerQuery=$MAX_SAMPLES size=${SIZE_LETTER:-default})" >&2
  "$BIN" \
    -storageDataPath="$DATADIR/storage" \
    -retentionPeriod=100y \
    -search.latencyOffset=0s \
    -search.disableCache \
    -search.maxSamplesPerQuery="$MAX_SAMPLES" \
    "${VM_SEARCH_WORKERS_ARGS[@]}" \
    -search.maxQueryDuration=30m \
    -maxInsertRequestSize=134217728 \
    "${VM_MEM_ARGS[@]}" \
    -httpListenAddr="127.0.0.1:$PORT" \
    > "$DATADIR/victoriametrics.log" 2>&1 &
  SERVER_PID=$!
  for _ in $(seq 1 2400); do
    code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/health" 2>/dev/null || true)"
    if [[ "$code" == "200" ]]; then ready=1; break; fi
    if ! kill -0 "$SERVER_PID" 2>/dev/null; then
      echo "ERROR: victoria-metrics exited during startup; log:" >&2
      tail -n 40 "$DATADIR/victoriametrics.log" >&2 || true
      return 3
    fi
    sleep 0.5
  done
  [[ "$ready" == "1" ]] || {
    echo "ERROR: victoria-metrics not ready on :$PORT" >&2
    tail -n 40 "$DATADIR/victoriametrics.log" >&2 || true
    return 3
  }
}

start_victoriametrics

LOAD_JSON="$DATADIR/load.json"
if [[ "$QUERY_ONLY" == "1" ]]; then
  echo "[victoriametrics-single] BENCH_QUERY_ONLY=1: reusing loaded data in $DATADIR (load stats from its load.json)" >&2
else
  echo "[victoriametrics-single] loading dataset (remote-write -> /api/v1/write, shift=${SHIFT_S}s, connections=$CONNS)" >&2
  bench_loader \
    --dataset-dir "$DATASET_DIR" \
    --write-url "http://127.0.0.1:$PORT/api/v1/write" \
    --connections "$CONNS" \
    --remote-write-version "$RW_VERSION" \
    --time-shift-ms "$SHIFT_MS" > "$LOAD_JSON"
fi

if [[ "${BENCH_LOAD_ONLY:-0}" == "1" ]]; then
  echo "[victoriametrics-single] BENCH_LOAD_ONLY=1: skipping queries/results" >&2
  cat "$LOAD_JSON"
  exit 0
fi

# Flush in-memory buffers so samples are queryable and land on disk.
curl -sS "http://127.0.0.1:$PORT/internal/force_flush" >/dev/null 2>&1 || true
sleep 2

# Settle: force a full merge of every per-month partition before the query
# phase so every system is measured over fully compacted storage (canonical
# posture, see FAIRNESS.md). /internal/force_merge kicks the merges off in
# the background; vm_active_force_merges on /metrics reports how many are
# still running.
#
# Two races guarded here (same family as the ClickHouse OPTIMIZE FINAL
# silent no-op): (1) force_merge is async, so polling too early can see
# vm_active_force_merges=0 before the merges have even been scheduled and
# exit with nothing merged; (2) regular background merges
# (vm_active_merges) can still be running when the force merges finish.
# So the exit condition is BOTH gauges at zero on two consecutive polls,
# with a grace period before the first allowed exit. BENCH_SETTLE=0 skips;
# a kept dir rerun was already settled by its original run.
SETTLE_WAIT_S=0
SETTLE_SKIPPED=1
SETTLE_CAPPED=0
if [[ "${BENCH_SETTLE:-1}" == "1" && "$QUERY_ONLY" != "1" ]]; then
  SETTLE_SKIPPED=0
  SETTLE_MAX_S="${BENCH_VM_SETTLE_MAX_S:-14400}"
  SETTLE_GRACE_S=30
  SETTLE_T0="$(date +%s)"
  bench_log_settle victoriametrics-single 0% "stage=force-merge"
  curl -sS "http://127.0.0.1:$PORT/internal/force_merge" >/dev/null 2>&1 || true
  QUIET_POLLS=0
  while true; do
    METRICS_LINE="$(curl -s "http://127.0.0.1:$PORT/metrics" 2>/dev/null \
      | awk '/^vm_active_force_merges[{ ]/{f+=$2} /^vm_active_merges[{ ]/{b+=$2} END{printf "%.0f %.0f", f, b}')"
    read -r FORCE_ACTIVE BG_ACTIVE <<< "${METRICS_LINE:-0 0}" || true
    FORCE_ACTIVE="${FORCE_ACTIVE:-0}"
    BG_ACTIVE="${BG_ACTIVE:-0}"
    SETTLE_WAIT_S=$(( $(date +%s) - SETTLE_T0 ))
    if [[ "${FORCE_ACTIVE:-0}" == "0" && "${BG_ACTIVE:-0}" == "0" ]] && (( SETTLE_WAIT_S >= SETTLE_GRACE_S )); then
      QUIET_POLLS=$(( QUIET_POLLS + 1 ))
      if (( QUIET_POLLS >= 2 )); then
        bench_log_settle victoriametrics-single 100% "stage=force-merge waited_s=$SETTLE_WAIT_S"
        break
      fi
    else
      QUIET_POLLS=0
    fi
    if (( SETTLE_WAIT_S >= SETTLE_MAX_S )); then
      SETTLE_CAPPED=1
      bench_log_settle victoriametrics-single unknown \
        "stage=force-merge capped=true active_force_merges=$FORCE_ACTIVE active_merges=$BG_ACTIVE waited_s=$SETTLE_WAIT_S"
      break
    fi
    if (( SETTLE_WAIT_S % 120 == 0 )); then
      bench_log_settle victoriametrics-single unknown \
        "stage=force-merge active_force_merges=$FORCE_ACTIVE active_merges=$BG_ACTIVE waited_s=$SETTLE_WAIT_S"
    fi
    sleep 10
  done
fi

echo "[victoriametrics-single] running queries" >&2
Q_JSON="$DATADIR/vm_queries.json"
echo "VictoriaMetrics:"
bench_run_true_cold_queries \
  stop_victoriametrics start_victoriametrics \
  "http://127.0.0.1:$PORT/api/v1" victoriametrics-single "$MACHINE" \
  "$DATASET_DIR/manifest.json" "$SHIFT_S" "$DATADIR" "$Q_JSON"

# Measure after queries (VM may still be writing).
DATA_BYTES="$(du -sb "$DATADIR/storage" 2>/dev/null | awk '{print $1}')"
[[ -z "$DATA_BYTES" ]] && DATA_BYTES=0

OUT="$RESULTS_DIR/$MACHINE.json"
python3 - "$LOAD_JSON" "$Q_JSON" "$OUT" "$DATA_BYTES" "$MACHINE" "$DATASET_DIR/manifest.json" "victoria-metrics-$VERSION" "$BIN_URL" "$(bench_run_date_iso)" "$SETTLE_WAIT_S" "$SETTLE_SKIPPED" "$SETTLE_CAPPED" <<'PY'
import json, sys
(load_p, q_p, out_p, data_b, machine, manifest_p, version, bin_url, run_date,
 settle_s, settle_skipped, settle_capped) = sys.argv[1:13]
load = json.load(open(load_p))
q = json.load(open(q_p))
manifest = json.load(open(manifest_p))
res = {
    "backend": "victoriametrics-single",
    "date": run_date,
    "version": version,
    "binary_source": bin_url,
    "machine": machine,
    "scale": manifest.get("scale"),
    "scale_size": manifest.get("scale_size"),
    "days": manifest.get("days"),
    "total_samples": load["total_samples"],
    "load_time_s": load["load_time_s"],
    "samples_per_sec": load["samples_per_sec"],
    "loader": load,
    "data_size_bytes": int(data_b or 0),
    "data_size_detail": {
        "storage_data_path_bytes": int(data_b or 0),
        "note": "VictoriaMetrics -storageDataPath directory size after load+settle.",
    },
    "settle": {
        "strategy": "force_flush + force_merge",
        "wait_s": int(settle_s or 0),
        "skipped": settle_skipped == "1",
        "capped": settle_capped == "1",
        "note": "/internal/force_flush then /internal/force_merge, waiting for vm_active_force_merges and vm_active_merges to both reach 0 on two consecutive polls (30s grace against the async start race), before queries.",
    },
    "storage_accounting": "vm_data_dir",
    "time_shift_s": q.get("time_shift"),
    "query_posture": q["query_posture"],
    "query_lifecycle": q["query_lifecycle"],
    "queries": q["queries"],
}
json.dump(res, open(out_p, "w"), indent=2, sort_keys=True)
open(out_p, "a").write("\n")
print(f"Load time: {load['load_time_s']:.3f}")
print(f"Data size: {int(data_b or 0)}")
PY

bench_attach_host "$OUT"
echo "[victoriametrics-single] wrote $OUT" >&2
