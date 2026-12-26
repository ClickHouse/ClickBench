#!/usr/bin/env bash
# Grafana Mimir adapter (monolithic native binary, filesystem blocks).
#
# Env knobs:
#   BENCH_MIMIR_VERSION  default 3.2.7
#   BENCH_REMOTE_WRITE_VERSION  1 or 2 (default 2)
#   BENCH_MIMIR_PORT     listen port (default 19009)
#   BENCH_MIMIR_MAX_QUERY_MSG_BYTES  query-path gRPC message cap (default
#                        scales with the size profile letter)
#   BENCH_ONLY_QUERIES   comma-separated query names to rerun; writes the
#                        subset to BENCH_QUERY_OUT and leaves the full result
#                        file untouched
#   BENCH_TIME_SHIFT_S   shared shift (seconds)
#   BENCH_MACHINE        results label
#   BENCH_LOAD_ONLY      1 to exit after the timed load (parallelism sweeps)
#   BENCH_SETTLE         0 to skip the post-load settle (head drain +
#                        compactor idle wait)
#   BENCH_MIMIR_SETTLE_MAX_S    settle wait cap in seconds (default 14400)
#   BENCH_MIMIR_SETTLE_QUIET_S  compactor quiet window (default 300)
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
RESULTS_DIR="$(bench_results_dir mimir)"
VERSION="${BENCH_MIMIR_VERSION:-3.2.7}"
PORT="${BENCH_MIMIR_PORT:-19009}"
# Quarter of the host cores: Mimir's ingester carries more per-sample overhead
# than Prometheus (distributor hop + ingester); higher counts grow the heap
# past physical memory during backfill without improving throughput.
CONNS="${BENCH_LOAD_CONNECTIONS:-$(bench_quarter_cpus)}"
SHIFT_S="${BENCH_TIME_SHIFT_S:-0}"
SHIFT_MS=$(( SHIFT_S * 1000 ))
RW_VERSION="$(bench_remote_write_version 2)"
MACHINE="${BENCH_MACHINE:-$(hostname -s 2>/dev/null || echo local)}"

if [[ ! -f "$DATASET_DIR/manifest.json" ]]; then
  echo "ERROR: dataset not found in $DATASET_DIR (run generate.py first)" >&2
  exit 2
fi
bench_assert_no_peers

LINUX_GOARCH="$(bench_linux_arch go)"
BIN_URL="https://github.com/grafana/mimir/releases/download/mimir-$VERSION/mimir-$LINUX_GOARCH"
BIN="$(bench_fetch_file \
  "$BIN_URL" \
  "mimir-$VERSION")"

QUERY_ONLY="${BENCH_QUERY_ONLY:-0}"
if [[ "$QUERY_ONLY" == "1" ]]; then
  DATADIR="${BENCH_DATA_DIR:?BENCH_QUERY_ONLY=1 requires BENCH_DATA_DIR (kept data dir from a previous run)}"
  if [[ ! -f "$DATADIR/load.json" ]]; then
    echo "ERROR: $DATADIR has no load.json (not a kept run dir)" >&2
    exit 2
  fi
else
  DATADIR="$(bench_mktemp_data timeseries-mimir)"
fi
mkdir -p "$DATADIR"/{data/tsdb,data/blocks,data/rules,data/compactor} "$RESULTS_DIR"

# Wide per-pod panels return a response that grows with the pod count: the
# s14_24h_iops_by_pod payload is ~282 MB at L and ~485 MB at XL, over the
# committed 300 MB query-path gRPC cap (HTTP 413 too_large_entry). That cap is
# a transport limit, not a capability limit, so scale it with the size profile;
# BENCH_MIMIR_MAX_QUERY_MSG_BYTES overrides.
SIZE_LETTER="$(bench_size_letter "$DATASET_DIR")"
case "${SIZE_LETTER^^}" in
  XXL) QUERY_MSG_DEFAULT=2147483648 ;;
  XL)  QUERY_MSG_DEFAULT=1073741824 ;;
  *)   QUERY_MSG_DEFAULT=314572800 ;;
esac
QUERY_MSG_BYTES="${BENCH_MIMIR_MAX_QUERY_MSG_BYTES:-$QUERY_MSG_DEFAULT}"
QUERY_TIMEOUT="${BENCH_MIMIR_QUERY_TIMEOUT:-$(bench_single_host_query_timeout "$SIZE_LETTER")}"
# The push-path caps must stay at least as large as the query-path cap so the
# shared server/ingester gRPC limits never become the smaller bound.
GRPC_MSG_BYTES=1073741824
(( QUERY_MSG_BYTES > GRPC_MSG_BYTES )) && GRPC_MSG_BYTES="$QUERY_MSG_BYTES"

# The committed config uses /data paths, ports 9009/9095, and the L-sized
# message caps; rewrite all three for this run.
# gRPC defaults to 9095 and collides with other leftovers; keep it 100 above
# the HTTP port (19009 -> 19109).
CONFIG="$DATADIR/mimir.yaml"
GRPC_PORT=$(( PORT + 100 ))
sed -e "s|/data|$DATADIR/data|g" \
    -e "s|http_listen_port: 9009|http_listen_port: $PORT|" \
    -e "s|grpc_listen_port: 9095|grpc_listen_port: $GRPC_PORT|" \
    -e "s|314572800|$QUERY_MSG_BYTES|g" \
    -e "s|1073741824|$GRPC_MSG_BYTES|g" \
    -e "s|30m|$QUERY_TIMEOUT|g" \
    "$PDIR/config/mimir.yaml" > "$CONFIG"

SERVER_PID=""
cleanup() {
  local status=$?
  [[ -n "$SERVER_PID" ]] && kill "$SERVER_PID" >/dev/null 2>&1 || true
  [[ -n "$SERVER_PID" ]] && wait "$SERVER_PID" 2>/dev/null || true
  bench_log_failure "$status" "$DATADIR"
  if [[ "${BENCH_KEEP:-0}" == "1" || "$QUERY_ONLY" == "1" ]]; then
    # Query-only reruns never delete the dir: it belongs to the original run.
    echo "[mimir] kept data dir: $DATADIR" >&2
  else
    rm -rf "$DATADIR" 2>/dev/null || true
  fi
  return 0
}
trap cleanup EXIT

GOMEMLIMIT_BYTES=$(( $(awk '/MemTotal/ {print $2}' /proc/meminfo) * 1024 * 85 / 100 ))
# Mimir only auto-wires the query-frontend's address for the `all` target; a
# hand-listed module set fails to initialise it ("missing address").
MIMIR_TARGET="all"
# The store-gateway serves the uploaded blocks, and after a restart it starts
# with none synced. Restarts must wait for the sync; the pre-load start must
# not, because the bucket is still empty then.
MIMIR_REQUIRE_BLOCK_SYNC=0
if [[ "$QUERY_ONLY" == "1" ]]; then
  MIMIR_REQUIRE_BLOCK_SYNC=1
fi
stop_mimir() {
  local pid="$SERVER_PID"
  [[ -n "$pid" ]] || { echo "ERROR: Mimir PID is empty" >&2; return 1; }
  kill -0 "$pid" 2>/dev/null || {
    bench_note_topology_death Mimir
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
  echo "ERROR: Mimir did not stop" >&2
  return 1
}

start_mimir() {
  local ready=0 code block_sync_t0 blocks_loaded
  echo "[mimir] starting mimir $VERSION (native monolithic, whole machine, query_msg_bytes=$QUERY_MSG_BYTES, query_timeout=$QUERY_TIMEOUT, size=${SIZE_LETTER:-default})" >&2
  ( cd "$DATADIR" && exec env GOMEMLIMIT="$GOMEMLIMIT_BYTES" "$BIN" -config.file="$CONFIG" -target="$MIMIR_TARGET" ) \
    > "$DATADIR/mimir.log" 2>&1 &
  SERVER_PID=$!
  for _ in $(seq 1 2400); do
    code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/ready" 2>/dev/null || true)"
    if [[ "$code" == "200" ]]; then ready=1; break; fi
    if ! kill -0 "$SERVER_PID" 2>/dev/null; then
      echo "ERROR: mimir exited during startup; log:" >&2
      tail -n 60 "$DATADIR/mimir.log" >&2 || true
      return 3
    fi
    sleep 0.5
  done
  [[ "$ready" == "1" ]] || {
    echo "ERROR: mimir not ready on :$PORT (last /ready != 200)" >&2
    tail -n 60 "$DATADIR/mimir.log" >&2 || true
    return 3
  }
  if [[ "$MIMIR_REQUIRE_BLOCK_SYNC" == "1" ]]; then
    block_sync_t0="$(date +%s)"
    while true; do
      blocks_loaded="$(
        curl -s "http://127.0.0.1:$PORT/metrics" 2>/dev/null \
          | awk '$1 ~ /^cortex_bucket_store_blocks_loaded/ {s+=$NF} END{printf "%.0f", s}'
      )"
      if [[ "${blocks_loaded:-0}" != "0" ]]; then
        echo "[mimir] store gateway loaded $blocks_loaded blocks" >&2
        break
      fi
      if (( $(date +%s) - block_sync_t0 >= ${BENCH_MIMIR_BLOCK_SYNC_MAX_S:-1800} )); then
        echo "ERROR: Mimir loaded no persisted blocks after ${BENCH_MIMIR_BLOCK_SYNC_MAX_S:-1800}s" >&2
        return 3
      fi
      if ! kill -0 "$SERVER_PID" 2>/dev/null; then
        echo "ERROR: mimir exited during block sync; log:" >&2
        tail -n 60 "$DATADIR/mimir.log" >&2 || true
        return 3
      fi
      sleep 5
    done
  fi
}

start_mimir

WRITE_URL="http://127.0.0.1:$PORT/api/v1/push"
QUERY_BASE="http://127.0.0.1:$PORT/prometheus/api/v1"

LOAD_JSON="$DATADIR/load.json"
if [[ "$QUERY_ONLY" == "1" ]]; then
  echo "[mimir] BENCH_QUERY_ONLY=1: reusing loaded data in $DATADIR (load stats from its load.json)" >&2
else
  echo "[mimir] loading dataset (remote-write v$RW_VERSION -> /api/v1/push, shift=${SHIFT_S}s, connections=$CONNS)" >&2
  bench_loader \
    --dataset-dir "$DATASET_DIR" \
    --write-url "$WRITE_URL" \
    --connections "$CONNS" \
    --max-skew-minutes "$BENCH_PROM_HEAD_MAX_SKEW_MIN" \
    --remote-write-version "$RW_VERSION" \
    --time-shift-ms "$SHIFT_MS" > "$LOAD_JSON"
fi

if [[ "${BENCH_LOAD_ONLY:-0}" == "1" ]]; then
  echo "[mimir] BENCH_LOAD_ONLY=1: skipping queries/results" >&2
  cat "$LOAD_JSON"
  exit 0
fi

# Ingester needs a moment to make samples queryable. Do NOT call
# /ingester/flush after a ~1B-sample bulk load; it can hang/OOM the
# monolithic process. limits.query_ingesters_within: 744h covers the
# full dataset from the ingester without requiring a store sync.
sleep 3

# Settle: wait for all compaction to finish before the query phase so every
# system is measured over fully compacted storage (see README.md). Mimir has
# no safe force-compact call (see the /ingester/flush
# warning above), so the wait is passive, made fast by two config changes
# (head_compaction_idle_timeout: 1m and compactor.compaction_interval: 1m):
#   1. head drained -- cortex_ingester_memory_series reaches 0 once the idle
#      timeout has compacted the final head range and truncation dropped the
#      in-memory series;
#   2. compactor idle -- at least one compactor run completed, no planned
#      compactions remaining, and the group-compaction counter flat for a
#      full quiet window (with 1m planning passes, a flat counter means no
#      runnable work remains).
# BENCH_SETTLE=0 skips; a kept dir rerun was already settled originally.
SETTLE_WAIT_S=0
SETTLE_SKIPPED=1
SETTLE_CAPPED=0
MEM_SERIES=""
PLANNED=""
if [[ "${BENCH_SETTLE:-1}" == "1" && "$QUERY_ONLY" != "1" ]]; then
  SETTLE_SKIPPED=0
  SETTLE_MAX_S="${BENCH_MIMIR_SETTLE_MAX_S:-14400}"
  QUIET_TARGET_S="${BENCH_MIMIR_SETTLE_QUIET_S:-300}"
  SETTLE_T0="$(date +%s)"
  bench_log_settle mimir 0% "stage=head-drain cap_s=$SETTLE_MAX_S"
  MEM_SERIES_INITIAL=""
  GROUP_TOTAL=""
  QUIET_S=0
  while true; do
    METRICS="$(curl -s "http://127.0.0.1:$PORT/metrics" 2>/dev/null)"
    MEM_SERIES="$(awk '/^cortex_ingester_memory_series /{printf "%.0f", $2}' <<<"$METRICS")"
    [[ -z "$MEM_SERIES_INITIAL" && -n "$MEM_SERIES" ]] && MEM_SERIES_INITIAL="$MEM_SERIES"
    PLANNED="$(awk '/^cortex_compactor_remaining_planned_compactions /{printf "%.0f", $2}' <<<"$METRICS")"
    RUNS_DONE="$(awk '/^cortex_compactor_runs_completed_total /{s+=$2} END{printf "%.0f", s}' <<<"$METRICS")"
    GROUP_COMPACT="$(awk '/^cortex_compactor_group_compactions_total /{s+=$2} END{printf "%.0f", s}' <<<"$METRICS")"
    # PLANNED defaults absent->0: the gauge registers lazily on the first
    # compactor run, and the RUNS_DONE + flat-counter conditions already
    # guarantee a completed pass with no follow-up work.
    if [[ "${MEM_SERIES:-1}" == "0" && "${PLANNED:-0}" == "0" && "${RUNS_DONE:-0}" != "0" \
          && -n "$GROUP_COMPACT" && "$GROUP_COMPACT" == "$GROUP_TOTAL" ]]; then
      QUIET_S=$(( QUIET_S + 15 ))
    else
      QUIET_S=0
      GROUP_TOTAL="$GROUP_COMPACT"
    fi
    SETTLE_WAIT_S=$(( $(date +%s) - SETTLE_T0 ))
    if (( QUIET_S >= QUIET_TARGET_S )); then
      bench_log_settle mimir 100% \
        "stage=compactor-idle memory_series=${MEM_SERIES:-unknown} planned=${PLANNED:-unknown} quiet_s=$QUIET_S waited_s=$SETTLE_WAIT_S"
      break
    fi
    if (( SETTLE_WAIT_S >= SETTLE_MAX_S )); then
      SETTLE_CAPPED=1
      SETTLE_PROGRESS="$(bench_progress_remaining "$MEM_SERIES_INITIAL" "${MEM_SERIES:-}")"
      SETTLE_STAGE=head-drain
      [[ "${MEM_SERIES:-}" == "0" ]] && { SETTLE_PROGRESS=unknown; SETTLE_STAGE=compactor-idle; }
      if [[ "$SETTLE_STAGE" == "head-drain" ]]; then
        bench_log_settle_stage mimir "$SETTLE_PROGRESS" \
          "stage=$SETTLE_STAGE capped=true memory_series=${MEM_SERIES:-unknown} planned=${PLANNED:-unknown} group_compactions=${GROUP_COMPACT:-unknown} waited_s=$SETTLE_WAIT_S"
      else
        bench_log_settle mimir unknown \
          "stage=$SETTLE_STAGE capped=true memory_series=${MEM_SERIES:-unknown} planned=${PLANNED:-unknown} group_compactions=${GROUP_COMPACT:-unknown} waited_s=$SETTLE_WAIT_S"
      fi
      break
    fi
    if (( SETTLE_WAIT_S % 300 < 15 )); then
      SETTLE_PROGRESS="$(bench_progress_remaining "$MEM_SERIES_INITIAL" "${MEM_SERIES:-}")"
      SETTLE_STAGE=head-drain
      [[ "${MEM_SERIES:-}" == "0" ]] && { SETTLE_PROGRESS=unknown; SETTLE_STAGE=compactor-idle; }
      if [[ "$SETTLE_STAGE" == "head-drain" ]]; then
        bench_log_settle_stage mimir "$SETTLE_PROGRESS" \
          "stage=$SETTLE_STAGE memory_series=${MEM_SERIES:-unknown} planned=${PLANNED:-unknown} runs_done=${RUNS_DONE:-unknown} group_compactions=${GROUP_COMPACT:-unknown} quiet_s=$QUIET_S waited_s=$SETTLE_WAIT_S"
      else
        bench_log_settle mimir unknown \
          "stage=$SETTLE_STAGE memory_series=${MEM_SERIES:-unknown} planned=${PLANNED:-unknown} runs_done=${RUNS_DONE:-unknown} group_compactions=${GROUP_COMPACT:-unknown} quiet_s=$QUIET_S waited_s=$SETTLE_WAIT_S"
      fi
    fi
    sleep 15
  done
fi

MIMIR_REQUIRE_BLOCK_SYNC=1

DATA_BYTES="$(du -sb "$DATADIR/data" 2>/dev/null | awk '{print $1}')" || true
[[ -z "$DATA_BYTES" ]] && DATA_BYTES=0

echo "[mimir] running queries" >&2
Q_JSON="$DATADIR/mimir_queries.json"
# BENCH_ONLY_QUERIES reruns a named subset (used to retry queries that failed
# on a cap this run raises). A subset cannot stand in for the recorded result,
# so it goes to its own file and the caller merges it.
if [[ -n "${BENCH_ONLY_QUERIES:-}" ]]; then
  Q_JSON="${BENCH_QUERY_OUT:-$DATADIR/mimir_queries.subset.json}"
fi
echo "Mimir:"
bench_run_true_cold_queries \
  stop_mimir start_mimir "$QUERY_BASE" mimir "$MACHINE" \
  "$DATASET_DIR/manifest.json" "$SHIFT_S" "$DATADIR" "$Q_JSON" \
  "${BENCH_ONLY_QUERIES:-}"

if [[ -n "${BENCH_ONLY_QUERIES:-}" ]]; then
  echo "[mimir] subset run wrote $Q_JSON; full result left untouched" >&2
  exit 0
fi

OUT="$RESULTS_DIR/$MACHINE.json"
python3 - "$LOAD_JSON" "$Q_JSON" "$OUT" "$DATA_BYTES" "$MACHINE" "$DATASET_DIR/manifest.json" "mimir-$VERSION" "$BIN_URL" "$(bench_run_date_iso)" "$SETTLE_WAIT_S" "$SETTLE_SKIPPED" "$SETTLE_CAPPED" "${MEM_SERIES:-}" "${PLANNED:-}" <<'PY'
import json, sys
(load_p, q_p, out_p, data_b, machine, manifest_p, version, bin_url, run_date,
 settle_s, settle_skipped, settle_capped, mem_series, planned) = sys.argv[1:15]
load = json.load(open(load_p))
q = json.load(open(q_p))
manifest = json.load(open(manifest_p))
res = {
    "backend": "mimir",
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
        "data_dir_bytes": int(data_b or 0),
        "note": "Mimir filesystem backend: du of the run's data dir (tsdb + blocks + ruler dirs).",
    },
    "settle": {
        "strategy": "head_drain + compactor_idle",
        "wait_s": int(settle_s or 0),
        "skipped": settle_skipped == "1",
        "capped": settle_capped == "1",
        "memory_series_at_query": int(mem_series) if mem_series else None,
        "planned_compactions_at_query": int(planned) if planned else None,
        "note": "passive wait (no safe force-compact in monolithic Mimir) for the ingester head to drain to 0 series and the compactor to go idle, before storage accounting and queries.",
    },
    "storage_accounting": "mimir_filesystem_blocks",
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
echo "[mimir] wrote $OUT" >&2
