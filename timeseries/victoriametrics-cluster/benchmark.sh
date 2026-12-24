#!/usr/bin/env bash
# VictoriaMetrics cluster adapter (pinned native cluster release binaries).
#
# Single-host 1+1+1, replication factor 1.
#
# Env knobs:
#   BENCH_VM_VERSION          default 1.159.0 (same pin family as single-node)
#   BENCH_REMOTE_WRITE_VERSION  1 or 2 (default 1; VictoriaMetrics advertises v1 only)
#   BENCH_VMINSERT_PORT       local vminsert HTTP (default 18480)
#   BENCH_VMSELECT_PORT       local vmselect HTTP (default 18481)
#   BENCH_VMSTORAGE_PORT      local vmstorage HTTP (default 18482)
#   BENCH_VM_REQUESTS_PER_FRAME  split each loader frame into this many requests
#   BENCH_TIME_SHIFT_S        shared shift
#   BENCH_MACHINE             results label
#   BENCH_LOAD_ONLY           1 to exit after the timed load
#   BENCH_SETTLE              0 to skip the post-load settle
#   BENCH_VM_SETTLE_MAX_S     settle wait cap seconds; 0 means no cap
#   BENCH_KEEP                1 to keep data dir
#   BENCH_QUERY_ONLY          1 to skip the load and rerun queries
#   BENCH_DATA_DIR            kept data dir from a previous BENCH_KEEP=1 run
set -euo pipefail

PDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$PDIR/.." && pwd)"
# shellcheck source=../lib/bench_common.sh
source "$ROOT/lib/bench_common.sh"

SYSTEM="victoriametrics-cluster"
DATASET_DIR="${BENCH_DATASET_DIR:-$ROOT/dataset}"
RESULTS_DIR="$(bench_results_dir "$SYSTEM")"
VERSION="${BENCH_VM_VERSION:-1.159.0}"
INSERT_PORT="${BENCH_VMINSERT_PORT:-18480}"
SELECT_PORT="${BENCH_VMSELECT_PORT:-18481}"
STORAGE_PORT="${BENCH_VMSTORAGE_PORT:-18482}"
CONNS="${BENCH_LOAD_CONNECTIONS:-$(bench_host_cpus)}"
REQUESTS_PER_FRAME="${BENCH_VM_REQUESTS_PER_FRAME:-1}"
SHIFT_S="${BENCH_TIME_SHIFT_S:-0}"
SHIFT_MS=$(( SHIFT_S * 1000 ))
RW_VERSION="$(bench_remote_write_version 1)"
MACHINE="${BENCH_MACHINE:-$(hostname -s 2>/dev/null || echo local)}"
WRITE_URL="http://127.0.0.1:$INSERT_PORT/insert/0/prometheus/api/v1/write"
QUERY_BASE="http://127.0.0.1:$SELECT_PORT/select/0/prometheus/api/v1"

if [[ ! -f "$DATASET_DIR/manifest.json" ]]; then
  echo "ERROR: dataset not found in $DATASET_DIR (run generate.py first)" >&2
  exit 2
fi
bench_assert_no_peers

LINUX_GOARCH="$(bench_linux_arch go)"
CLUSTER_URL="https://github.com/VictoriaMetrics/VictoriaMetrics/releases/download/v$VERSION/victoria-metrics-$LINUX_GOARCH-v$VERSION-cluster.tar.gz"
VMSTORAGE_BIN="$(bench_fetch_tarball_binary \
  "$CLUSTER_URL" \
  "vmstorage-prod" \
  "vmstorage-$VERSION")"
VMINSERT_BIN="$(bench_fetch_tarball_binary \
  "$CLUSTER_URL" \
  "vminsert-prod" \
  "vminsert-$VERSION")"
VMSELECT_BIN="$(bench_fetch_tarball_binary \
  "$CLUSTER_URL" \
  "vmselect-prod" \
  "vmselect-$VERSION")"

QUERY_ONLY="${BENCH_QUERY_ONLY:-0}"
if [[ "$QUERY_ONLY" == "1" ]]; then
  DATADIR="${BENCH_DATA_DIR:?BENCH_QUERY_ONLY=1 requires BENCH_DATA_DIR (kept data dir from a previous run)}"
  if [[ ! -f "$DATADIR/load.json" ]]; then
    echo "ERROR: $DATADIR has no load.json (not a kept run dir)" >&2
    exit 2
  fi
else
  DATADIR="$(bench_mktemp_data timeseries-vmcluster)"
fi
mkdir -p "$RESULTS_DIR"

STORAGE_PID=""
INSERT_PID=""
SELECT_PID=""
cleanup() {
  local status=$?
  for pid in "$SELECT_PID" "$INSERT_PID" "$STORAGE_PID"; do
    [[ -n "$pid" ]] && kill "$pid" >/dev/null 2>&1 || true
  done
  for pid in "$SELECT_PID" "$INSERT_PID" "$STORAGE_PID"; do
    [[ -n "$pid" ]] && wait "$pid" 2>/dev/null || true
  done
  bench_log_failure "$status" "$DATADIR"
  if [[ "${BENCH_KEEP:-0}" == "1" || "$QUERY_ONLY" == "1" ]]; then
    echo "[victoriametrics-cluster] kept data dir: $DATADIR" >&2
  else
    rm -rf "$DATADIR" 2>/dev/null || true
  fi
  return 0
}
trap cleanup EXIT

wait_http_ready() {
  local name="$1" url="$2" pid="${3:-}" log="${4:-}" tries="$5"
  local ready=0 code
  for _ in $(seq 1 "$tries"); do
    code="$(curl -s -o /dev/null -w '%{http_code}' "$url/health" 2>/dev/null || true)"
    if [[ "$code" == "200" ]]; then ready=1; break; fi
    if [[ -n "$pid" ]] && ! kill -0 "$pid" 2>/dev/null; then
      echo "ERROR: $name exited during startup; log:" >&2
      tail -n 40 "$log" >&2 || true
      return 3
    fi
    sleep 0.5
  done
  [[ "$ready" == "1" ]] || {
    echo "ERROR: $name not ready at $url" >&2
    [[ -n "$log" ]] && tail -n 40 "$log" >&2 || true
    return 3
  }
}

VM_MEM_ARGS=()
[[ -n "${BENCH_VM_MEMORY_ALLOWED_PERCENT:-}" ]] && \
  VM_MEM_ARGS+=(-memory.allowedPercent="$BENCH_VM_MEMORY_ALLOWED_PERCENT")

# Scale -search.maxSamplesPerQuery with size profile (see victoriametrics-single).
SIZE_LETTER="${BENCH_SIZE:-${BENCH_SIZE_PATH:-}}"
if [[ -z "$SIZE_LETTER" && -f "$DATASET_DIR/manifest.json" ]]; then
  SIZE_LETTER="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("scale_size") or "")' "$DATASET_DIR/manifest.json")"
fi
case "${SIZE_LETTER^^}" in
  XXL) MAX_SAMPLES_DEFAULT=500000000000 ;;
  XL)  MAX_SAMPLES_DEFAULT=20000000000 ;;
  *)   MAX_SAMPLES_DEFAULT=5000000000 ;;
esac
MAX_SAMPLES="${BENCH_VM_MAX_SAMPLES_PER_QUERY:-$MAX_SAMPLES_DEFAULT}"
VM_SEARCH_WORKERS_ARGS=()
if [[ "${SIZE_LETTER^^}" == "XXL" ]]; then
  VM_SEARCH_WORKERS_ARGS+=(-search.maxWorkersPerQuery=64)
fi

stop_vm_cluster() {
  local pid
  for pid in "$SELECT_PID" "$INSERT_PID" "$STORAGE_PID"; do
    [[ -n "$pid" ]] || { echo "ERROR: VictoriaMetrics cluster PID is empty" >&2; return 1; }
    kill -0 "$pid" 2>/dev/null || {
      bench_note_topology_death "VictoriaMetrics cluster process $pid"
      wait "$pid" 2>/dev/null || true
      continue
    }
    kill "$pid" || return 1
  done
  for pid in "$SELECT_PID" "$INSERT_PID" "$STORAGE_PID"; do
    for _ in $(seq 1 240); do
      kill -0 "$pid" 2>/dev/null || break
      sleep 0.5
    done
    if kill -0 "$pid" 2>/dev/null; then
      echo "ERROR: VictoriaMetrics cluster process $pid did not stop" >&2
      return 1
    fi
    wait "$pid" 2>/dev/null || true
  done
  SELECT_PID=""
  INSERT_PID=""
  STORAGE_PID=""
}

start_vm_cluster() {
  echo "[victoriametrics-cluster] starting victoria-metrics cluster $VERSION (1 vmstorage + 1 vminsert + 1 vmselect)" >&2
  "$VMSTORAGE_BIN" \
    -storageDataPath="$DATADIR/storage" \
    -retentionPeriod=100y \
    "${VM_MEM_ARGS[@]}" \
    -httpListenAddr="127.0.0.1:$STORAGE_PORT" \
    > "$DATADIR/vmstorage.log" 2>&1 &
  STORAGE_PID=$!

  READY_TRIES=120
  [[ "$QUERY_ONLY" == "1" ]] && READY_TRIES=2400
  wait_http_ready vmstorage "http://127.0.0.1:$STORAGE_PORT" "$STORAGE_PID" "$DATADIR/vmstorage.log" "$READY_TRIES" || return

  "$VMINSERT_BIN" \
    -storageNode="127.0.0.1:8400" \
    -httpListenAddr="127.0.0.1:$INSERT_PORT" \
    -maxInsertRequestSize=134217728 \
    "${VM_MEM_ARGS[@]}" \
    > "$DATADIR/vminsert.log" 2>&1 &
  INSERT_PID=$!

  "$VMSELECT_BIN" \
    -storageNode="127.0.0.1:8401" \
    -httpListenAddr="127.0.0.1:$SELECT_PORT" \
    -search.latencyOffset=0s \
    -search.disableCache \
    -search.maxSamplesPerQuery="$MAX_SAMPLES" \
    "${VM_SEARCH_WORKERS_ARGS[@]}" \
    -search.maxQueryDuration=30m \
    "${VM_MEM_ARGS[@]}" \
    > "$DATADIR/vmselect.log" 2>&1 &
  SELECT_PID=$!

  wait_http_ready vminsert "http://127.0.0.1:$INSERT_PORT" "$INSERT_PID" "$DATADIR/vminsert.log" 240 || return
  wait_http_ready vmselect "http://127.0.0.1:$SELECT_PORT" "$SELECT_PID" "$DATADIR/vmselect.log" 240 || return
}

start_vm_cluster

LOAD_JSON="$DATADIR/load.json"
if [[ "$QUERY_ONLY" == "1" ]]; then
  echo "[victoriametrics-cluster] BENCH_QUERY_ONLY=1: reusing loaded data (load stats from $DATADIR/load.json)" >&2
else
  echo "[victoriametrics-cluster] loading dataset (remote-write -> $WRITE_URL, shift=${SHIFT_S}s, connections=$CONNS)" >&2
  bench_loader \
    --dataset-dir "$DATASET_DIR" \
    --write-url "$WRITE_URL" \
    --connections "$CONNS" \
    --requests-per-frame "$REQUESTS_PER_FRAME" \
    --remote-write-version "$RW_VERSION" \
    --time-shift-ms "$SHIFT_MS" > "$LOAD_JSON"
fi

if [[ "${BENCH_LOAD_ONLY:-0}" == "1" ]]; then
  echo "[victoriametrics-cluster] BENCH_LOAD_ONLY=1: skipping queries/results" >&2
  cat "$LOAD_JSON"
  exit 0
fi

SETTLE_WAIT_S=0
SETTLE_SKIPPED=1
SETTLE_CAPPED=0
SETTLE_NODES_JSON="$DATADIR/settle_nodes.json"
echo '[]' > "$SETTLE_NODES_JSON"
STORAGE_URLS=("http://127.0.0.1:$STORAGE_PORT")
if [[ "${BENCH_SETTLE:-1}" == "1" && "$QUERY_ONLY" != "1" ]]; then
  SETTLE_SKIPPED=0
  if [[ -n "${BENCH_VM_SETTLE_MAX_S:-}" ]]; then
    SETTLE_MAX_S="$BENCH_VM_SETTLE_MAX_S"
  else
    SETTLE_MAX_S=14400
  fi
  SETTLE_GRACE_S=30
  SETTLE_T0="$(date +%s)"
  bench_log_settle victoriametrics-cluster 0% \
    "stage=force-merge nodes=${#STORAGE_URLS[@]}"
  for url in "${STORAGE_URLS[@]}"; do
    curl -sS "$url/internal/force_flush" >/dev/null
  done
  sleep 2
  for url in "${STORAGE_URLS[@]}"; do
    curl -sS "$url/internal/force_merge" >/dev/null
  done
  declare -A QUIET_POLLS
  for url in "${STORAGE_URLS[@]}"; do QUIET_POLLS["$url"]=0; done
  while true; do
    ALL_QUIET=1
    NODE_ROWS=""
    for url in "${STORAGE_URLS[@]}"; do
      METRICS_LINE="$(curl -s "$url/metrics" \
        | awk '/^vm_active_force_merges[{ ]/{f+=$2} /^vm_active_merges[{ ]/{b+=$2} END{printf "%.0f %.0f", f, b}')"
      read -r FORCE_ACTIVE BG_ACTIVE <<< "${METRICS_LINE:-0 0}" || true
      FORCE_ACTIVE="${FORCE_ACTIVE:-0}"
      BG_ACTIVE="${BG_ACTIVE:-0}"
      SETTLE_WAIT_S=$(( $(date +%s) - SETTLE_T0 ))
      if [[ "$FORCE_ACTIVE" == "0" && "$BG_ACTIVE" == "0" ]] && (( SETTLE_WAIT_S >= SETTLE_GRACE_S )); then
        QUIET_POLLS["$url"]=$(( ${QUIET_POLLS["$url"]} + 1 ))
      else
        QUIET_POLLS["$url"]=0
        ALL_QUIET=0
      fi
      NODE_ROWS+="${url} ${FORCE_ACTIVE} ${BG_ACTIVE} ${QUIET_POLLS[$url]}"$'\n'
      if (( ${QUIET_POLLS["$url"]} < 2 )); then
        ALL_QUIET=0
      fi
    done
    if [[ "$ALL_QUIET" == "1" ]]; then
      bench_log_settle victoriametrics-cluster 100% "stage=force-merge waited_s=$SETTLE_WAIT_S"
      break
    fi
    if [[ "$SETTLE_MAX_S" != "0" ]] && (( SETTLE_WAIT_S >= SETTLE_MAX_S )); then
      SETTLE_CAPPED=1
      bench_log_settle victoriametrics-cluster unknown "stage=force-merge capped=true waited_s=$SETTLE_WAIT_S"
      break
    fi
    if (( SETTLE_WAIT_S % 120 == 0 )); then
      bench_log_settle victoriametrics-cluster unknown "stage=force-merge waited_s=$SETTLE_WAIT_S"
      printf '%s' "$NODE_ROWS" >&2
    fi
    sleep 10
  done
  python3 - "$SETTLE_NODES_JSON" "$NODE_ROWS" <<'PY'
import json, sys
path, rows = sys.argv[1], sys.argv[2]
nodes = []
for line in rows.splitlines():
    if not line.strip():
        continue
    url, force, bg, quiet = line.split()
    nodes.append({
        "http": url,
        "vm_active_force_merges": int(force),
        "vm_active_merges": int(bg),
        "quiet_polls": int(quiet),
    })
json.dump(nodes, open(path, "w"))
PY
fi

echo "[victoriametrics-cluster] running queries" >&2
Q_JSON="$DATADIR/vm_queries.json"
ONLY_ARGS=()
if [[ -n "${BENCH_ONLY_QUERIES:-}" ]]; then
  IFS=',' read -r -a ONLY_NAMES <<< "$BENCH_ONLY_QUERIES"
  for name in "${ONLY_NAMES[@]}"; do
    [[ -n "$name" ]] && ONLY_ARGS+=(--only "$name")
  done
  Q_JSON="${BENCH_QUERY_OUT:-$DATADIR/vm_queries.subset.json}"
fi
echo "VictoriaMetrics cluster:"
if [[ -n "${BENCH_ONLY_QUERIES:-}" ]]; then
  python3 "$ROOT/lib/query_runner.py" \
    --api-base "$QUERY_BASE" \
    --queries "$ROOT/queries.promql" \
    --manifest "$DATASET_DIR/manifest.json" \
    --time-shift "$SHIFT_S" \
    --backend "$SYSTEM" \
    --machine "$MACHINE" \
    --out "$Q_JSON" \
    ${ONLY_ARGS[@]+"${ONLY_ARGS[@]}"}
else
  bench_run_true_cold_queries \
    stop_vm_cluster start_vm_cluster \
    "http://127.0.0.1:$SELECT_PORT/select/0/prometheus/api/v1" \
    "$SYSTEM" "$MACHINE" "$DATASET_DIR/manifest.json" \
    "$SHIFT_S" "$DATADIR" "$Q_JSON"
fi

if [[ -n "${BENCH_ONLY_QUERIES:-}" ]]; then
  echo "[victoriametrics-cluster] subset run wrote $Q_JSON; full result left untouched" >&2
  exit 0
fi

DATA_BYTES="$(du -sb "$DATADIR/storage" 2>/dev/null | awk '{print $1}')"
STORAGE_BYTES_FILE="$DATADIR/storage_bytes.json"
python3 -c 'import json,sys; json.dump([{"id":"local","path":sys.argv[1],"bytes":int(sys.argv[2])}], open(sys.argv[3],"w"))' \
  "$DATADIR/storage" "${DATA_BYTES:-0}" "$STORAGE_BYTES_FILE"

OUT="$RESULTS_DIR/$MACHINE.json"
python3 - "$LOAD_JSON" "$Q_JSON" "$OUT" "$STORAGE_BYTES_FILE" "$MACHINE" \
  "$DATASET_DIR/manifest.json" "victoria-metrics-cluster-$VERSION" "$CLUSTER_URL" \
  "$(bench_run_date_iso)" "$SETTLE_WAIT_S" "$SETTLE_SKIPPED" "$SETTLE_CAPPED" \
  "$SETTLE_NODES_JSON" "$ROOT" <<'PY'
import json, os, sys
sys.path.insert(0, sys.argv[-1])
from lib.vmcluster_result import (
    build_result,
    load_storage_bytes,
)

(load_p, q_p, out_p, bytes_p, machine, manifest_p, version, bin_url, run_date,
 settle_s, settle_skipped, settle_capped, settle_nodes_p, root) = sys.argv[1:]

load = json.load(open(load_p))
q = json.load(open(q_p))
manifest = json.load(open(manifest_p))
total, nodes = load_storage_bytes(bytes_p)
detail = {
    "storage_data_path_bytes_total": int(total or 0),
    "nodes": nodes,
    "note": "Sum of du -sb on every vmstorage -storageDataPath after settle. Includes RF copies and indexdb.",
}
if len(nodes) == 1:
    detail["storage_data_path_bytes"] = nodes[0]["bytes"]

settle_nodes = json.load(open(settle_nodes_p)) if os.path.exists(settle_nodes_p) else []
settle = {
    "strategy": "force_flush + force_merge",
    "wait_s": int(settle_s or 0),
    "skipped": settle_skipped == "1",
    "capped": settle_capped == "1",
    "nodes": settle_nodes,
    "note": "Every vmstorage /internal/force_flush then /internal/force_merge; wait until vm_active_force_merges and vm_active_merges are 0 on two consecutive polls (30s grace).",
}
res = build_result(
    load=load,
    queries=q,
    machine=machine,
    manifest=manifest,
    version=version,
    binary_source=bin_url,
    run_date=run_date,
    data_size_bytes=total or 0,
    data_size_detail=detail,
    settle=settle,
)
json.dump(res, open(out_p, "w"), indent=2, sort_keys=True)
open(out_p, "a").write("\n")
print(f"Load time: {load['load_time_s']:.3f}")
print(f"Data size: {int(total or 0)}")
PY

bench_attach_host "$OUT"
echo "[victoriametrics-cluster] wrote $OUT" >&2
