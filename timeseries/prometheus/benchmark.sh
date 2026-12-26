#!/usr/bin/env bash
# Prometheus benchmark target (pinned native release binary).
#
# Starts open-source Prometheus with the remote-write receiver enabled, loads the
# SAME canonical remote-write dataset (timed), measures on-disk TSDB size, and
# runs the SAME fixed PromQL query set via the native /api/v1/query[_range].
#
# Env knobs:
#   BENCH_PROM_VERSION     pinned release (default 3.17.0)
#   BENCH_REMOTE_WRITE_VERSION  1 or 2 (default 2)
#   BENCH_TIME_SHIFT_S     seconds added to sample + query times (default 0)
#   BENCH_PROM_PORT        listen port (default 19090)
#   BENCH_PROM_SETTLE_MAX_S  post-load settle cap covering head drain AND the
#                          compaction-idle wait (default 10800)
#   BENCH_PROM_SETTLE_QUIET_S  seconds compactions_total must stay flat to
#                          count as idle (default 300)
#   BENCH_PROM_WAL_COMPRESSION  0 to write the WAL uncompressed (default 1;
#                          0 at XL)
#   BENCH_PROM_START_MAX_S  startup timeout, including the WAL replay, which
#                          can be hundreds of GiB at XL (default 7200)
#   BENCH_PROM_STOP_MAX_S  graceful stop timeout (default 600)
#   BENCH_SETTLE           0 to skip the post-load settle entirely
#   BENCH_MACHINE          machine label for the results file (default: hostname)
#   BENCH_LOAD_ONLY        1 to exit after the timed load (parallelism sweeps)
#   BENCH_KEEP             1 to keep the data dir for inspection
#   BENCH_QUERY_ONLY       1 to skip the load and rerun queries against a kept
#                          data dir; requires BENCH_DATA_DIR and the same
#                          BENCH_TIME_SHIFT_S as the original load. Load stats
#                          are reused from the kept run's load.json and the
#                          post-load settle is skipped (the kept TSDB is
#                          already compacted)
#   BENCH_DATA_DIR         kept data dir from a previous BENCH_KEEP=1 run
set -euo pipefail

PDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$PDIR/.." && pwd)"
# shellcheck source=../lib/bench_common.sh
source "$ROOT/lib/bench_common.sh"

DATASET_DIR="${BENCH_DATASET_DIR:-$ROOT/dataset}"
RESULTS_DIR="$(bench_results_dir prometheus)"

VERSION="${BENCH_PROM_VERSION:-3.17.0}"
PORT="${BENCH_PROM_PORT:-19090}"
SIZE_LETTER="$(bench_size_letter "$DATASET_DIR")"
# Quarter of the host cores: ingest is head-append bound well below this
# point, and on multi-week backfills cumulative TSDB head growth (not
# throughput) is the binding constraint -- higher counts outrun head
# compaction and drive the process past physical memory before the load
# completes, without improving throughput.
CONNS="${BENCH_LOAD_CONNECTIONS:-$(bench_single_host_load_connections "$SIZE_LETTER")}"
LOAD_PACE_MS="${BENCH_LOAD_PACE_MS:-$(bench_prometheus_load_pace_ms "$SIZE_LETTER")}"
WAL_COMPRESSION="${BENCH_PROM_WAL_COMPRESSION:-$(bench_prometheus_wal_compression "$SIZE_LETTER")}"
WAL_FLAG=--storage.tsdb.wal-compression
[[ "$WAL_COMPRESSION" == "1" ]] || WAL_FLAG=--no-storage.tsdb.wal-compression
QUERY_TIMEOUT="${BENCH_PROM_QUERY_TIMEOUT:-$(bench_single_host_query_timeout "$SIZE_LETTER")}"
QUERY_MAX_SAMPLES="${BENCH_PROM_QUERY_MAX_SAMPLES:-$(bench_single_host_query_max_samples "$SIZE_LETTER")}"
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
BIN_URL="https://github.com/prometheus/prometheus/releases/download/v$VERSION/prometheus-$VERSION.$LINUX_GOARCH.tar.gz"
BIN="$(bench_fetch_tarball_binary \
  "$BIN_URL" \
  "prometheus-$VERSION.$LINUX_GOARCH/prometheus" \
  "prometheus-$VERSION")"

QUERY_ONLY="${BENCH_QUERY_ONLY:-0}"
if [[ "$QUERY_ONLY" == "1" ]]; then
  DATADIR="${BENCH_DATA_DIR:?BENCH_QUERY_ONLY=1 requires BENCH_DATA_DIR (kept data dir from a previous run)}"
  if [[ ! -f "$DATADIR/load.json" ]]; then
    echo "ERROR: $DATADIR has no load.json (not a kept run dir)" >&2
    exit 2
  fi
else
  DATADIR="$(bench_mktemp_data timeseries-prom)"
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
    echo "[prometheus] kept data dir: $DATADIR" >&2
  else
    rm -rf "$DATADIR" 2>/dev/null || true
  fi
  return 0
}
trap cleanup EXIT

stop_prometheus() {
  local pid="$SERVER_PID" stop_max_s="${BENCH_PROM_STOP_MAX_S:-600}" tries
  [[ -n "$pid" ]] || { echo "ERROR: prometheus PID is empty" >&2; return 1; }
  kill -0 "$pid" 2>/dev/null || {
    bench_note_topology_death prometheus
    wait "$pid" 2>/dev/null || true
    SERVER_PID=""
    return 0
  }
  [[ "$stop_max_s" =~ ^[0-9]+$ ]] || {
    echo "ERROR: BENCH_PROM_STOP_MAX_S must be a non-negative integer" >&2
    return 1
  }
  kill "$pid" || return 1
  tries=$((stop_max_s * 2))
  for _ in $(seq 1 "$tries"); do
    if ! kill -0 "$pid" 2>/dev/null; then
      wait "$pid" 2>/dev/null || true
      SERVER_PID=""
      return 0
    fi
    sleep 0.5
  done
  echo "ERROR: prometheus did not stop within ${stop_max_s}s" >&2
  kill -KILL "$pid" 2>/dev/null || true
  wait "$pid" 2>/dev/null || true
  SERVER_PID=""
  return 1
}

start_prometheus() {
  local ready=0 code
  echo "[prometheus] starting prometheus $VERSION (native, whole machine, size=${SIZE_LETTER:-default}, connections=$CONNS, pace_ms=$LOAD_PACE_MS, wal_compression=$WAL_COMPRESSION, query_timeout=$QUERY_TIMEOUT, query_max_samples=$QUERY_MAX_SAMPLES)" >&2
  "$BIN" \
    --config.file="$PDIR/config/prometheus.yml" \
    --storage.tsdb.path="$DATADIR/tsdb" \
    --storage.tsdb.retention.time=3650d \
    "$WAL_FLAG" \
    --web.enable-remote-write-receiver \
    --web.enable-admin-api \
    --web.listen-address="127.0.0.1:$PORT" \
    --query.timeout="$QUERY_TIMEOUT" \
    --query.max-samples="$QUERY_MAX_SAMPLES" \
    > "$DATADIR/prometheus.log" 2>&1 &
  SERVER_PID=$!
  for _ in $(seq 1 "$(( ${BENCH_PROM_START_MAX_S:-7200} * 2 ))"); do
    code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/-/ready" 2>/dev/null || true)"
    if [[ "$code" == "200" ]]; then ready=1; break; fi
    if ! kill -0 "$SERVER_PID" 2>/dev/null; then
      echo "ERROR: prometheus exited during startup; log:" >&2
      tail -n 30 "$DATADIR/prometheus.log" >&2 || true
      return 3
    fi
    sleep 0.5
  done
  [[ "$ready" == "1" ]] || {
    echo "ERROR: prometheus not ready on :$PORT" >&2
    tail -n 30 "$DATADIR/prometheus.log" >&2 || true
    return 3
  }
}

start_prometheus

LOAD_JSON="$DATADIR/load.json"
if [[ "$QUERY_ONLY" == "1" ]]; then
  echo "[prometheus] BENCH_QUERY_ONLY=1: reusing loaded data in $DATADIR (load stats from its load.json)" >&2
else
  echo "[prometheus] loading dataset (remote-write v$RW_VERSION -> /api/v1/write, shift=${SHIFT_S}s, connections=$CONNS)" >&2
  # Prometheus 3.8+ hard-caps snappy-decoded remote-write bodies at 32 MiB.
  # One scale-64 dataset frame decompresses well above that, so split each
  # frame into series-chunked requests (same samples, smaller HTTP bodies).
  bench_loader \
    --dataset-dir "$DATASET_DIR" \
    --write-url "http://127.0.0.1:$PORT/api/v1/write" \
    --connections "$CONNS" \
    --max-skew-minutes "$BENCH_PROM_HEAD_MAX_SKEW_MIN" \
    --pace-ms "$LOAD_PACE_MS" \
    --requests-per-frame "${BENCH_PROM_REQUESTS_PER_FRAME:-16}" \
    --remote-write-version "$RW_VERSION" \
    --time-shift-ms "$SHIFT_MS" > "$LOAD_JSON"
fi

if [[ "${BENCH_LOAD_ONLY:-0}" == "1" ]]; then
  echo "[prometheus] BENCH_LOAD_ONLY=1: skipping settle/queries/results" >&2
  cat "$LOAD_JSON"
  exit 0
fi

# Post-load settle: an accelerated backfill outruns head compaction (one
# pass per minute), leaving days of the window in an uncompacted head whose
# index makes even 1h queries scan orders of magnitude more chunks than a
# steady-state head would hold. Wait until the head has drained to its
# steady-state span (min time within 3h of the window end) or a hard cap
# elapses; either way the wait and the head state at query start are
# recorded in the result JSON.
END_UNIX="$(python3 -c "import json;print(json.load(open('$DATASET_DIR/manifest.json'))['end_unix'])")"
HEAD_TARGET_MS=$(( (END_UNIX + SHIFT_S - 3*3600) * 1000 ))
SETTLE_MAX_S="${BENCH_PROM_SETTLE_MAX_S:-$(bench_single_host_settle_max_s "$SIZE_LETTER")}"
# A kept TSDB was already settled by its original run; an empty replayed head
# would also report a sentinel min time that confuses the drain check.
SETTLE_SKIPPED=0
[[ "$QUERY_ONLY" == "1" ]] && { SETTLE_MAX_S=0; SETTLE_SKIPPED=1; }
# BENCH_SETTLE=0 skips the whole settle and queries the just-ingested state.
[[ "${BENCH_SETTLE:-1}" != "1" ]] && { SETTLE_MAX_S=0; SETTLE_SKIPPED=1; }
SETTLE_T0="$(date +%s)"
SETTLE_WAIT_S=0
SETTLE_CAPPED=0
HEAD_START_MS=""
bench_log_settle prometheus 0% "stage=head-drain target_ms=$HEAD_TARGET_MS"
while true; do
  HEAD_MIN_MS="$(curl -s "http://127.0.0.1:$PORT/metrics" 2>/dev/null \
    | awk '/^prometheus_tsdb_head_min_time /{printf "%.0f", $2}')"
  [[ -z "$HEAD_START_MS" && -n "$HEAD_MIN_MS" ]] && HEAD_START_MS="$HEAD_MIN_MS"
  SETTLE_WAIT_S=$(( $(date +%s) - SETTLE_T0 ))
  if [[ -n "$HEAD_MIN_MS" && "$HEAD_MIN_MS" -ge "$HEAD_TARGET_MS" ]]; then
    bench_log_settle_stage prometheus 100% "stage=head-drain waited_s=$SETTLE_WAIT_S"
    break
  fi
  if (( SETTLE_WAIT_S >= SETTLE_MAX_S )); then
    [[ "$SETTLE_MAX_S" -gt 0 ]] && SETTLE_CAPPED=1
    bench_log_settle_stage prometheus "$(bench_progress_between "$HEAD_START_MS" "${HEAD_MIN_MS:-}" "$HEAD_TARGET_MS")" \
      "stage=head-drain capped=true target_ms=$HEAD_TARGET_MS current_ms=${HEAD_MIN_MS:-unknown} waited_s=$SETTLE_WAIT_S"
    break
  fi
  if (( SETTLE_WAIT_S % 120 == 0 )); then
    bench_log_settle_stage prometheus "$(bench_progress_between "$HEAD_START_MS" "${HEAD_MIN_MS:-}" "$HEAD_TARGET_MS")" \
      "stage=head-drain current_ms=${HEAD_MIN_MS:-unknown} target_ms=$HEAD_TARGET_MS waited_s=$SETTLE_WAIT_S"
  fi
  sleep 15
done
HEAD_MIN_AT_QUERY="${HEAD_MIN_MS:-}"

# Second settle phase: block compaction. Prometheus has no force-compact API,
# so wait passively until the compactor goes idle -- no block being populated,
# no WAL checkpoint being written, and the compaction counter flat for a full
# quiet window (the planner runs every minute, so a flat counter means no
# runnable work remains). Shares the overall SETTLE_MAX_S cap with the head
# drain above, except that a running checkpoint is always waited for: the
# first query stops Prometheus, which cannot happen before it ends.
QUIET_TARGET_S="${BENCH_PROM_SETTLE_QUIET_S:-300}"
COMPACT_TOTAL=""
QUIET_S=0
CHECKPOINTING=1
while (( SETTLE_MAX_S > 0 && (SETTLE_WAIT_S < SETTLE_MAX_S || CHECKPOINTING) )); do
  METRICS="$(curl -s "http://127.0.0.1:$PORT/metrics" 2>/dev/null)"
  POPULATING="$(awk '/^prometheus_tsdb_compaction_populating_block /{printf "%.0f", $2}' <<<"$METRICS")"
  TOTAL="$(awk '/^prometheus_tsdb_compactions_total /{printf "%.0f", $2}' <<<"$METRICS")"
  CHECKPOINTING=0
  bench_prometheus_checkpointing <<<"$METRICS" && CHECKPOINTING=1
  if [[ "$CHECKPOINTING" == "0" && "${POPULATING:-0}" == "0" && -n "$TOTAL" && "$TOTAL" == "$COMPACT_TOTAL" ]]; then
    QUIET_S=$(( QUIET_S + 15 ))
    if (( QUIET_S >= QUIET_TARGET_S )); then
      SETTLE_WAIT_S=$(( $(date +%s) - SETTLE_T0 ))
      bench_log_settle prometheus 100% \
        "stage=compaction-idle compactions_total=$TOTAL quiet_s=$QUIET_S waited_s=$SETTLE_WAIT_S"
      break
    fi
  else
    QUIET_S=0
    COMPACT_TOTAL="$TOTAL"
  fi
  sleep 15
  SETTLE_WAIT_S=$(( $(date +%s) - SETTLE_T0 ))
  if (( SETTLE_WAIT_S % 300 < 15 )); then
    bench_log_settle prometheus unknown \
      "stage=compaction-idle compactions_total=${TOTAL:-unknown} populating=${POPULATING:-unknown} checkpointing=$CHECKPOINTING quiet_s=$QUIET_S waited_s=$SETTLE_WAIT_S"
  fi
done
if (( SETTLE_WAIT_S >= SETTLE_MAX_S )) && [[ "$SETTLE_MAX_S" -gt 0 ]]; then
  SETTLE_CAPPED=1
  bench_log_settle prometheus unknown "stage=compaction-idle capped=true waited_s=$SETTLE_WAIT_S"
fi
COMPACTIONS_AT_QUERY="${COMPACT_TOTAL:-}"

TSDB_BYTES="$(du -sb "$DATADIR/tsdb" 2>/dev/null | awk '{print $1}')"
[[ -z "$TSDB_BYTES" ]] && TSDB_BYTES=0
TSDB_STATUS="$(curl -s "http://127.0.0.1:$PORT/api/v1/status/tsdb" 2>/dev/null || echo '{}')"

echo "[prometheus] running queries" >&2
Q_JSON="$DATADIR/prom_queries.json"
echo "Prometheus:"
bench_run_true_cold_queries \
  stop_prometheus start_prometheus \
  "http://127.0.0.1:$PORT/api/v1" prometheus "$MACHINE" \
  "$DATASET_DIR/manifest.json" "$SHIFT_S" "$DATADIR" "$Q_JSON"

OUT="$RESULTS_DIR/$MACHINE.json"
python3 - "$LOAD_JSON" "$Q_JSON" "$OUT" "$TSDB_BYTES" "$MACHINE" "$DATASET_DIR/manifest.json" "prometheus-$VERSION" "$BIN_URL" "$(bench_run_date_iso)" "$SETTLE_WAIT_S" "$HEAD_MIN_AT_QUERY" "$SETTLE_CAPPED" "$COMPACTIONS_AT_QUERY" "$SETTLE_SKIPPED" <<PY
import json, sys
(load_p, q_p, out_p, tsdb_b, machine, manifest_p, version, bin_url, run_date,
 settle_s, head_min, settle_capped, compactions, settle_skipped) = sys.argv[1:15]
load = json.load(open(load_p))
q = json.load(open(q_p))
manifest = json.load(open(manifest_p))
status = json.loads('''$TSDB_STATUS''') if '''$TSDB_STATUS'''.strip() else {}
head = (status.get("data") or {}).get("headStats", {}) if isinstance(status, dict) else {}
res = {
    "backend": "prometheus",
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
    "data_size_bytes": int(tsdb_b or 0),
    "data_size_detail": {
        "tsdb_dir_bytes": int(tsdb_b or 0),
        "wal_compression": "$WAL_COMPRESSION" == "1",
        "head_series": head.get("numSeries"),
        "head_samples": head.get("numSamples"),
        "note": "Prometheus size is the live TSDB dir (WAL + head chunks + any blocks); short loads stay in the head and are not block-compacted.",
    },
    "settle": {
        "strategy": "head_drain + compaction_idle",
        "wait_s": int(settle_s or 0),
        "settle_wait_s": int(settle_s or 0),
        "skipped": settle_skipped == "1",
        "capped": settle_capped == "1",
        "head_min_time_ms_at_query": int(head_min) if head_min else None,
        "compactions_total_at_query": int(compactions) if compactions else None,
        "note": "post-load wait for the head to drain to steady-state span, then for block compaction to go idle (populating=0, no WAL checkpoint in progress, compactions_total flat for the quiet window), before queries",
    },
    "storage_accounting": "prom_live_tsdb_dir",
    "time_shift_s": q.get("time_shift"),
    "query_posture": q["query_posture"],
    "query_lifecycle": q["query_lifecycle"],
    "queries": q["queries"],
}
json.dump(res, open(out_p, "w"), indent=2, sort_keys=True)
open(out_p, "a").write("\n")
print(f"Load time: {load['load_time_s']:.3f}")
print(f"Data size: {int(tsdb_b or 0)}")
PY

bench_attach_host "$OUT"
echo "[prometheus] wrote $OUT" >&2
