#!/usr/bin/env bash
# Thanos benchmark target (pinned native release binaries, sidecar topology,
# no object storage).
#
# Topology: Prometheus ingests via its native remote-write receiver (the same
# pinned release, config posture, and loader parallelism as the prometheus
# adapter), a `thanos sidecar` exposes that live TSDB over the StoreAPI gRPC
# protocol, and `thanos query` (PromQL fan-out, Thanos engine by default)
# answers StoreAPI requests. Loads the SAME canonical remote-write dataset
# (timed), measures the on-disk TSDB size, and runs the SAME fixed PromQL query
# set via /api/v1/query[_range].
#
# This adapter serves two leaderboard entries, selected by BENCH_THANOS_SYSTEM:
#   thanos                 stock topology, queries `thanos query` directly
#   thanos-query-frontend  adds `thanos query-frontend` in front of the querier
#                          (BENCH_THANOS_FRONTEND=1) so long range queries are
#                          split into sequential time chunks
# They are separate entries because splitting changes the query execution shape,
# not just a tuning constant. See ../thanos-query-frontend/README.md.
#
# Why ingest via Prometheus and not `thanos receive` (see README.md for the
# short version): receive is Thanos's own remote-write product, but it
# disables the TSDB's append-pressure compaction and replaces it with a
# wall-clock head-compaction tick (once per --tsdb.max-block-duration, 2h
# default) and has NO append backpressure, so this harness's ~500x wall-clock
# backfill piles the whole dataset into in-memory heads long before the first
# tick: unpaced scale-64 loads hard-wedged both a 61 GB driver and a 32 GB
# c6a.4xlarge, with and without GOMEMLIMIT. A receive-based adapter needed a
# bespoke paced load (feed ~2-day slices, SIGTERM-flush receive between
# slices to force its shutdown-path head flush, restart, repeat) to survive
# at all, and its StoreAPI read path then held ~29 GB live streaming the 30d
# high-cardinality queries -- twice fatal on a 32 GB host (kernel OOM-kill,
# then a hard kernel wedge). In production receive ingests at wall-clock
# speed and its 2h tick is adequate; under this benchmark's accelerated
# replay it cannot absorb the stream through its own write path without
# harness-side pacing that no other system needs. The sidecar topology is
# the other canonical Thanos deployment (Prometheus scrapes/ingests, Thanos
# provides global query), keeps the ingest tier production-shaped, and
# isolates what Thanos adds over raw Prometheus: the StoreAPI gRPC hop and
# the Thanos PromQL engine.
#
# Env knobs:
#   BENCH_THANOS_VERSION   pinned thanos release (default 0.42.5)
#   BENCH_THANOS_PROM_VERSION  pinned prometheus release (default 3.17.0) for
#                          the ingest tier, same as the prometheus adapter
#   BENCH_REMOTE_WRITE_VERSION  1 or 2 (default 2)
#   BENCH_TIME_SHIFT_S     seconds added to sample + query times (default 0)
#   BENCH_THANOS_PROM_PORT     prometheus listen port (default 19090, same
#                          port the prometheus adapter uses so the peer
#                          guard catches leftovers from either adapter)
#   BENCH_THANOS_SIDECAR_GRPC_PORT  sidecar StoreAPI gRPC port (default 19091)
#   BENCH_THANOS_SIDECAR_HTTP_PORT  sidecar HTTP/metrics port (default 19191)
#   BENCH_THANOS_QUERY_PORT       query HTTP API port (default 19192)
#   BENCH_THANOS_QUERY_GRPC_PORT  query gRPC port (default 19092)
#   BENCH_THANOS_SYSTEM    leaderboard entry / results dir and backend label:
#                          thanos (default) or thanos-query-frontend
#   BENCH_THANOS_FRONTEND  1 to put `thanos query-frontend` in front of the
#                          querier (default 0). Set by the
#                          thanos-query-frontend adapter
#   BENCH_THANOS_FRONTEND_PORT    query-frontend HTTP port (default 19193);
#                          query_runner hits this when the frontend is enabled,
#                          and the frontend proxies to query
#   BENCH_THANOS_SPLIT_INTERVAL   --query-range.split-interval on the frontend
#                          (default 24h): long range queries are cut into
#                          chunks of this length so the sidecar never holds
#                          the full horizon live (observed ~21 GB RSS on a
#                          7d high-cardinality range without splitting)
#   BENCH_THANOS_MAX_QUERY_PARALLELISM  --query-range.max-query-parallelism
#                          (default 1): run split chunks sequentially so
#                          peak RSS stays under the 32 GB board host; the
#                          upstream default (14) would fan the chunks out
#                          and recreate the memory spike
#   BENCH_THANOS_PROMQL_ENGINE    query engine: prometheus|thanos (default
#                          thanos -- Thanos's own engine. S2 smoke A/B on a
#                          settled scale-8 dataset: 0.68x cold / 0.67x warm
#                          geomean vs the prometheus engine, up to 2.4x
#                          faster on heavy range aggregations, worst
#                          regression 1.14x on a trivial instant query,
#                          29/29 result fingerprints identical. The engine
#                          falls back to the prometheus engine per query for
#                          unsupported expressions)
#   BENCH_THANOS_QUERY_MAX_CONCURRENT  --query.max-concurrent (default 20,
#                          the thanos default; the suite is sequential and
#                          the S2 smoke confirmed max-concurrent=1 is within
#                          1% of the default -- a no-op, as expected)
#   BENCH_THANOS_STORE_SAMPLES_LIMIT  --store.limits.request-samples on the
#                          sidecar (default 1000000000 estimated samples,
#                          0 = off): refuse-not-die guard for StoreAPI
#                          requests that would balloon the serving processes
#                          past physical RAM (the 30d high-cardinality
#                          challenge queries stream ~4.4B samples; on the
#                          receive topology that held ~29 GB live and took
#                          down a 32 GB host twice). Enforced per-Send
#                          during streaming (pkg/store/limiter.go), so such
#                          a request aborts within seconds as a clean query
#                          error. Set ~10x above the largest answerable
#                          query (~100M samples) so it never refuses one the
#                          hardware can serve
#   BENCH_THANOS_STORE_RESPONSE_TIMEOUT  --store.response-timeout on the
#                          querier (default 5m, 0 = off): abort a query if
#                          a store sends NO frame for this long. The
#                          samples limit above cannot catch a store that
#                          produces nothing: on the 30d high-cardinality
#                          queries Prometheus's remote-read grinds in the
#                          selection phase without emitting a single frame
#                          -- the first scale-64 recorded attempt hung one
#                          such query for 9.3h (--query.timeout did not
#                          bound it), starved Prometheus so hard the
#                          sidecar's health probes failed, got the store
#                          evicted, and poisoned the two queries behind it
#                          with "No StoreAPIs available". With the timeout,
#                          the same query dies in ~302s with a clean
#                          "failed to receive any data in 5m0s" error and
#                          the suite continues. Answerable queries stream
#                          frames continuously (largest completes in
#                          seconds), so 5m of total silence means stuck,
#                          not slow
#   BENCH_THANOS_SETTLE_MAX_S  post-load settle cap covering head drain AND
#                          the compaction-idle wait (default 10800, same as
#                          the prometheus adapter)
#   BENCH_THANOS_SETTLE_QUIET_S  seconds compactions_total must stay flat to
#                          count as idle (default 300)
#   BENCH_THANOS_PROM_START_MAX_S  startup timeout of Prometheus, including
#                          the WAL replay (default 7200, same as the
#                          prometheus adapter)
#   BENCH_THANOS_STOP_MAX_S  graceful stop timeout for each topology process
#                          (default 600, same as the prometheus adapter)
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
# One adapter serves two leaderboard entries: `thanos` (stock sidecar topology)
# and `thanos-query-frontend` (same topology plus query-frontend range
# splitting). The caller picks the entry via BENCH_THANOS_SYSTEM, which selects
# both the results directory and the backend label.
SYSTEM="${BENCH_THANOS_SYSTEM:-thanos}"
RESULTS_DIR="$(bench_results_dir "$SYSTEM")"
FRONTEND="${BENCH_THANOS_FRONTEND:-0}"

VERSION="${BENCH_THANOS_VERSION:-0.42.5}"
PROM_VERSION="${BENCH_THANOS_PROM_VERSION:-3.17.0}"
PROM_PORT="${BENCH_THANOS_PROM_PORT:-19090}"
SIDECAR_GRPC_PORT="${BENCH_THANOS_SIDECAR_GRPC_PORT:-19091}"
SIDECAR_HTTP_PORT="${BENCH_THANOS_SIDECAR_HTTP_PORT:-19191}"
QUERY_PORT="${BENCH_THANOS_QUERY_PORT:-19192}"
QUERY_GRPC_PORT="${BENCH_THANOS_QUERY_GRPC_PORT:-19092}"
FRONTEND_PORT="${BENCH_THANOS_FRONTEND_PORT:-19193}"
SPLIT_INTERVAL="${BENCH_THANOS_SPLIT_INTERVAL:-24h}"
MAX_QUERY_PARALLELISM="${BENCH_THANOS_MAX_QUERY_PARALLELISM:-1}"
PROMQL_ENGINE="${BENCH_THANOS_PROMQL_ENGINE:-thanos}"
QUERY_MAX_CONCURRENT="${BENCH_THANOS_QUERY_MAX_CONCURRENT:-20}"
STORE_SAMPLES_LIMIT="${BENCH_THANOS_STORE_SAMPLES_LIMIT:-1000000000}"
STORE_RESPONSE_TIMEOUT="${BENCH_THANOS_STORE_RESPONSE_TIMEOUT:-5m}"
SIZE_LETTER="$(bench_size_letter "$DATASET_DIR")"
# Quarter of the host cores, the prometheus adapter's tuned default: ingest
# is head-append bound, and on multi-week backfills higher counts outrun
# head compaction and grow TSDB head memory past physical RAM (see
# prometheus/benchmark.sh).
CONNS="${BENCH_LOAD_CONNECTIONS:-$(bench_single_host_load_connections "$SIZE_LETTER")}"
LOAD_PACE_MS="${BENCH_LOAD_PACE_MS:-$(bench_single_host_load_pace_ms "$SIZE_LETTER")}"
# Experiment, not for main: no queries and no result file.
LOAD_PACE_MS="${BENCH_EXPERIMENT_PACE_VERSION:-$LOAD_PACE_MS}"
EXPERIMENT_FLAGS=()
[[ -n "${BENCH_EXPERIMENT_NOWALCOMPRESSION_VERSION:-}" ]] && EXPERIMENT_FLAGS+=( --no-storage.tsdb.wal-compression )
echo "[exp] flags=${EXPERIMENT_FLAGS[*]:-none} pace_ms=$LOAD_PACE_MS" >&2
QUERY_TIMEOUT="${BENCH_THANOS_QUERY_TIMEOUT:-$(bench_single_host_query_timeout "$SIZE_LETTER")}"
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
THANOS_BIN_URL="https://github.com/thanos-io/thanos/releases/download/v$VERSION/thanos-$VERSION.$LINUX_GOARCH.tar.gz"
THANOS_BIN="$(bench_fetch_tarball_binary \
  "$THANOS_BIN_URL" \
  "thanos-$VERSION.$LINUX_GOARCH/thanos" \
  "thanos-$VERSION")"
PROM_BIN_URL="https://github.com/prometheus/prometheus/releases/download/v$PROM_VERSION/prometheus-$PROM_VERSION.$LINUX_GOARCH.tar.gz"
PROM_BIN="$(bench_fetch_tarball_binary \
  "$PROM_BIN_URL" \
  "prometheus-$PROM_VERSION.$LINUX_GOARCH/prometheus" \
  "prometheus-$PROM_VERSION")"

QUERY_ONLY="${BENCH_QUERY_ONLY:-0}"
if [[ "$QUERY_ONLY" == "1" ]]; then
  DATADIR="${BENCH_DATA_DIR:?BENCH_QUERY_ONLY=1 requires BENCH_DATA_DIR (kept data dir from a previous run)}"
  if [[ ! -f "$DATADIR/load.json" ]]; then
    echo "ERROR: $DATADIR has no load.json (not a kept run dir)" >&2
    exit 2
  fi
else
  DATADIR="$(bench_mktemp_data timeseries-thanos)"
fi
mkdir -p "$RESULTS_DIR"
PROM_PID=""
SIDECAR_PID=""
QUERY_PID=""
FRONTEND_PID=""
cleanup() {
  local status=$?
  for pid in "$FRONTEND_PID" "$QUERY_PID" "$SIDECAR_PID" "$PROM_PID"; do
    [[ -n "$pid" ]] && kill "$pid" >/dev/null 2>&1 || true
  done
  for pid in "$FRONTEND_PID" "$QUERY_PID" "$SIDECAR_PID" "$PROM_PID"; do
    [[ -n "$pid" ]] && wait "$pid" 2>/dev/null || true
  done
  bench_log_failure "$status" "$DATADIR"
  if [[ "${BENCH_KEEP:-0}" == "1" || "$QUERY_ONLY" == "1" ]]; then
    # Query-only reruns never delete the dir: it belongs to the original run.
    echo "[thanos] kept data dir: $DATADIR" >&2
  else
    rm -rf "$DATADIR" 2>/dev/null || true
  fi
  return 0
}
trap cleanup EXIT

# --- prometheus (ingest tier) ------------------------------------------------
# Same flags and rationale as prometheus/benchmark.sh: the remote-write
# receiver enabled, retention effectively infinite, and the per-query guards
# raised so long-horizon queries are not refused by protective defaults.
# (Prometheus's own /api/v1 is never queried here -- the suite goes through
# thanos query -- but the sidecar reaches Prometheus's remote-read API, which
# sits behind the same --query.* guards for sample limits.)
# --- thanos sidecar (StoreAPI over the live Prometheus TSDB) ------------------
# No --objstore.config: nothing is uploaded, the sidecar only serves the
# StoreAPI (backed by Prometheus's remote-read API) to thanos query. The
# refuse-not-die samples limit lives here; see the knob comment up top.
SIDECAR_FLAGS=(
  --prometheus.url="http://127.0.0.1:$PROM_PORT"
  --tsdb.path="$DATADIR/tsdb"
  --http-address="127.0.0.1:$SIDECAR_HTTP_PORT"
  --grpc-address="127.0.0.1:$SIDECAR_GRPC_PORT"
)
if [[ "$STORE_SAMPLES_LIMIT" != "0" ]]; then
  SIDECAR_FLAGS+=( --store.limits.request-samples="$STORE_SAMPLES_LIMIT" )
fi
# --- thanos query (PromQL over the sidecar StoreAPI) --------------------------
# Query guards are raised from their defaults for the same reason as the
# Prometheus adapter: --query.timeout defaults to 2m while the 30d range
# queries legitimately need minutes at scale.
#
# Replica labels: the ingest Prometheus carries the external label
# replica="0" (the sidecar refuses to start without external labels), and
# thanos query merges external labels into every result series. Declaring it
# a replica label makes dedup strip it; otherwise every label-preserving
# query carries an extra replica label and its result fingerprint diverges
# from every other system (observed in the S0 smoke on the receive topology:
# 10/29 mismatches, all label-only).
#
# Partial response is DISABLED (--no-query.partial-response; the upstream
# default is enabled): with it on, a store failure mid-query comes back as an
# empty 2xx with a warning, which this harness would record as a successful
# empty result. Exactly that happened on the receive topology's first
# scale-64 recorded run (three 30d high-cardinality queries "succeeded"
# empty while receive lay OOM-killed in dmesg). Disabled, the same failure
# surfaces as a query ERROR, which the compatibility matrix reports honestly.
QUERY_FLAGS=(
  --http-address="127.0.0.1:$QUERY_PORT"
  --grpc-address="127.0.0.1:$QUERY_GRPC_PORT"
  --endpoint="127.0.0.1:$SIDECAR_GRPC_PORT"
  --query.timeout="$QUERY_TIMEOUT"
  --query.max-concurrent="$QUERY_MAX_CONCURRENT"
  --query.promql-engine="$PROMQL_ENGINE"
  --query.replica-label=replica
  --no-query.partial-response
)
if [[ "$STORE_RESPONSE_TIMEOUT" != "0" ]]; then
  QUERY_FLAGS+=( --store.response-timeout="$STORE_RESPONSE_TIMEOUT" )
fi
# --- thanos query-frontend (optional; the thanos-query-frontend entry) --------
# Off by default: the `thanos` entry queries `thanos query` directly, so it
# measures the stock sidecar topology and a query that exceeds the host's memory
# budget is recorded as an error. BENCH_THANOS_FRONTEND=1
# selects the separate `thanos-query-frontend` entry, which adds Thanos's own
# query-frontend in front of the querier.
#
# That entry exists because the 7d/30d high-cardinality queries drive the
# sidecar past physical RAM while buffering a single remote-read response.
# Query Frontend cuts each range into --query-range.split-interval chunks and,
# with max-query-parallelism=1, runs them one at a time, so peak RSS stays under
# the 32 GB board host and those queries return instead of erroring. The cost is
# latency: a 30d range becomes 30 sequential sub-queries. No response cache:
# this harness measures query latency against the live stack, not cache hits.
# Partial response stays disabled on the frontend for the same reason as on
# query: a mid-stream store failure must surface as an ERROR, not an empty 2xx.
#
# Two query-frontend range defaults are disabled to keep the evaluation grid
# identical to the direct querier. --no-query-range.align-range-with-step stops
# the frontend from snapping start/end outward to step multiples, which shifted
# timestamps and added a boundary point on ranges shorter than the split
# interval. --no-query-range.request-downsampled stops the frontend from
# rewriting the request to a downsampled resolution. With both off, range
# fingerprints match the unsplit querier except where a query window exceeds the
# split interval: at each chunk boundary a counter function (rate, increase,
# delta) can still gain or lose one boundary sample, so windowed long-range
# fingerprints may differ by that residual.
API_PORT="$QUERY_PORT"
if [[ "$FRONTEND" == "1" ]]; then
  API_PORT="$FRONTEND_PORT"
fi

stop_thanos_topology() {
  local pid_name status=0 stop_max_s="${BENCH_THANOS_STOP_MAX_S:-600}"
  local -a required=(QUERY_PID SIDECAR_PID PROM_PID)
  if [[ "$FRONTEND" == "1" ]]; then
    required=(FRONTEND_PID "${required[@]}")
  fi
  for pid_name in "${required[@]}"; do
    [[ -n "${!pid_name}" ]] || {
      echo "ERROR: Thanos topology PID is empty: $pid_name" >&2
      return 1
    }
  done
  if [[ "$FRONTEND" == "1" ]]; then
    bench_stop_process "$FRONTEND_PID" "Thanos query frontend" "$stop_max_s" || status=1
    FRONTEND_PID=""
  fi
  bench_stop_process "$QUERY_PID" "Thanos query" "$stop_max_s" || status=1
  QUERY_PID=""
  bench_stop_process "$SIDECAR_PID" "Thanos sidecar" "$stop_max_s" || status=1
  SIDECAR_PID=""
  bench_stop_process "$PROM_PID" "Thanos Prometheus" "$stop_max_s" || status=1
  PROM_PID=""
  return "$status"
}

wait_thanos_ready() {
  local name="$1" port="$2" pid="$3" log="$4" tries="$5" ready=0 code
  for _ in $(seq 1 "$tries"); do
    code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$port/-/ready" 2>/dev/null || true)"
    if [[ "$code" == "200" ]]; then ready=1; break; fi
    if ! kill -0 "$pid" 2>/dev/null; then
      echo "ERROR: $name exited during startup; log:" >&2
      tail -n 30 "$log" >&2 || true
      return 3
    fi
    sleep 0.5
  done
  [[ "$ready" == "1" ]] || {
    echo "ERROR: $name not ready on :$port" >&2
    tail -n 30 "$log" >&2 || true
    return 3
  }
}

start_thanos_topology() {
  echo "[thanos] starting prometheus $PROM_VERSION (ingest tier, size=${SIZE_LETTER:-default}, connections=$CONNS, pace_ms=$LOAD_PACE_MS, query_timeout=$QUERY_TIMEOUT, query_max_samples=$QUERY_MAX_SAMPLES)" >&2
  "$PROM_BIN" \
    --config.file="$PDIR/config/prometheus.yml" \
    --storage.tsdb.path="$DATADIR/tsdb" \
    --storage.tsdb.retention.time=3650d \
    --web.enable-remote-write-receiver \
    --web.enable-admin-api \
    --web.listen-address="127.0.0.1:$PROM_PORT" \
    --query.timeout="$QUERY_TIMEOUT" \
    --query.max-samples="$QUERY_MAX_SAMPLES" \
    ${EXPERIMENT_FLAGS[@]+"${EXPERIMENT_FLAGS[@]}"} \
    > "$DATADIR/prometheus.log" 2>&1 &
  PROM_PID=$!
  wait_thanos_ready prometheus "$PROM_PORT" "$PROM_PID" "$DATADIR/prometheus.log" \
    "$(( ${BENCH_THANOS_PROM_START_MAX_S:-7200} * 2 ))" || return

  echo "[thanos] starting thanos sidecar $VERSION" >&2
  "$THANOS_BIN" sidecar "${SIDECAR_FLAGS[@]}" > "$DATADIR/sidecar.log" 2>&1 &
  SIDECAR_PID=$!
  wait_thanos_ready "thanos sidecar" "$SIDECAR_HTTP_PORT" "$SIDECAR_PID" "$DATADIR/sidecar.log" 240 || return

  echo "[thanos] starting thanos query $VERSION (engine=$PROMQL_ENGINE)" >&2
  "$THANOS_BIN" query "${QUERY_FLAGS[@]}" > "$DATADIR/query.log" 2>&1 &
  QUERY_PID=$!
  wait_thanos_ready "thanos query" "$QUERY_PORT" "$QUERY_PID" "$DATADIR/query.log" 240 || return

  if [[ "$FRONTEND" == "1" ]]; then
    echo "[thanos] starting thanos query-frontend $VERSION" >&2
    "$THANOS_BIN" query-frontend \
      --http-address="127.0.0.1:$FRONTEND_PORT" \
      --query-frontend.downstream-url="http://127.0.0.1:$QUERY_PORT" \
      --query-range.split-interval="$SPLIT_INTERVAL" \
      --query-range.max-query-parallelism="$MAX_QUERY_PARALLELISM" \
      --no-query-range.align-range-with-step \
      --no-query-range.request-downsampled \
      --no-query-range.partial-response \
      > "$DATADIR/query-frontend.log" 2>&1 &
    FRONTEND_PID=$!
    wait_thanos_ready "thanos query-frontend" "$FRONTEND_PORT" "$FRONTEND_PID" "$DATADIR/query-frontend.log" 240 || return
  fi
}

start_thanos_topology

LOAD_JSON="$DATADIR/load.json"
if [[ "$QUERY_ONLY" == "1" ]]; then
  echo "[thanos] BENCH_QUERY_ONLY=1: reusing loaded data in $DATADIR (load stats from its load.json)" >&2
else
  echo "[thanos] loading dataset (remote-write v$RW_VERSION -> prometheus :$PROM_PORT/api/v1/write, shift=${SHIFT_S}s, connections=$CONNS)" >&2
  # Same 32 MiB Prometheus snappy-decode cap as the prometheus adapter.
  bench_loader \
    --dataset-dir "$DATASET_DIR" \
    --write-url "http://127.0.0.1:$PROM_PORT/api/v1/write" \
    --connections "$CONNS" \
    --pace-ms "$LOAD_PACE_MS" \
    --requests-per-frame "${BENCH_THANOS_REQUESTS_PER_FRAME:-16}" \
    --remote-write-version "$RW_VERSION" \
    --time-shift-ms "$SHIFT_MS" > "$LOAD_JSON"
fi

if [[ "${BENCH_LOAD_ONLY:-0}" == "1" ]]; then
  echo "[thanos] BENCH_LOAD_ONLY=1: skipping settle/queries/results" >&2
  cat "$LOAD_JSON"
  exit 0
fi

# Post-load settle: identical two-phase wait to the prometheus adapter,
# against the ingest Prometheus's /metrics -- it owns the TSDB here. Phase 1
# waits for the head to drain to its steady-state span; phase 2 waits for
# block compaction to go idle (no block being populated, no WAL checkpoint
# being written, and the compaction counter flat for a full quiet window).
# Same default cap (10800s) as the prometheus adapter so the two entries sit
# on comparably settled stores.
END_UNIX="$(python3 -c "import json;print(json.load(open('$DATASET_DIR/manifest.json'))['end_unix'])")"
HEAD_TARGET_MS=$(( (END_UNIX + SHIFT_S - 3*3600) * 1000 ))
SETTLE_MAX_S="${BENCH_THANOS_SETTLE_MAX_S:-$(bench_single_host_settle_max_s "$SIZE_LETTER")}"
SETTLE_SKIPPED=0
[[ "$QUERY_ONLY" == "1" ]] && { SETTLE_MAX_S=0; SETTLE_SKIPPED=1; }
[[ "${BENCH_SETTLE:-1}" != "1" ]] && { SETTLE_MAX_S=0; SETTLE_SKIPPED=1; }
SETTLE_T0="$(date +%s)"
SETTLE_WAIT_S=0
SETTLE_CAPPED=0
HEAD_START_MS=""
bench_log_settle thanos 0% "stage=head-drain target_ms=$HEAD_TARGET_MS"
while true; do
  HEAD_MIN_MS="$(curl -s "http://127.0.0.1:$PROM_PORT/metrics" 2>/dev/null \
    | awk '/^prometheus_tsdb_head_min_time /{printf "%.0f", $2}')"
  [[ -z "$HEAD_START_MS" && -n "$HEAD_MIN_MS" ]] && HEAD_START_MS="$HEAD_MIN_MS"
  SETTLE_WAIT_S=$(( $(date +%s) - SETTLE_T0 ))
  if [[ -n "$HEAD_MIN_MS" && "$HEAD_MIN_MS" -ge "$HEAD_TARGET_MS" ]]; then
    bench_log_settle_stage thanos 100% "stage=head-drain waited_s=$SETTLE_WAIT_S"
    break
  fi
  if (( SETTLE_WAIT_S >= SETTLE_MAX_S )); then
    [[ "$SETTLE_MAX_S" -gt 0 ]] && SETTLE_CAPPED=1
    bench_log_settle_stage thanos "$(bench_progress_between "$HEAD_START_MS" "${HEAD_MIN_MS:-}" "$HEAD_TARGET_MS")" \
      "stage=head-drain capped=true target_ms=$HEAD_TARGET_MS current_ms=${HEAD_MIN_MS:-unknown} waited_s=$SETTLE_WAIT_S"
    break
  fi
  if (( SETTLE_WAIT_S % 120 == 0 )); then
    bench_log_settle_stage thanos "$(bench_progress_between "$HEAD_START_MS" "${HEAD_MIN_MS:-}" "$HEAD_TARGET_MS")" \
      "stage=head-drain current_ms=${HEAD_MIN_MS:-unknown} target_ms=$HEAD_TARGET_MS waited_s=$SETTLE_WAIT_S"
  fi
  sleep 15
done
HEAD_MIN_AT_QUERY="${HEAD_MIN_MS:-}"

QUIET_TARGET_S="${BENCH_THANOS_SETTLE_QUIET_S:-300}"
COMPACT_TOTAL=""
QUIET_S=0
CHECKPOINTING=1
while (( SETTLE_MAX_S > 0 && (SETTLE_WAIT_S < SETTLE_MAX_S || CHECKPOINTING) )); do
  METRICS="$(curl -s "http://127.0.0.1:$PROM_PORT/metrics" 2>/dev/null)"
  POPULATING="$(awk '/^prometheus_tsdb_compaction_populating_block /{printf "%.0f", $2}' <<<"$METRICS")"
  TOTAL="$(awk '/^prometheus_tsdb_compactions_total /{printf "%.0f", $2}' <<<"$METRICS")"
  CHECKPOINTING=0
  bench_prometheus_checkpointing <<<"$METRICS" && CHECKPOINTING=1
  if [[ "$CHECKPOINTING" == "0" && "${POPULATING:-0}" == "0" && -n "$TOTAL" && "$TOTAL" == "$COMPACT_TOTAL" ]]; then
    QUIET_S=$(( QUIET_S + 15 ))
    if (( QUIET_S >= QUIET_TARGET_S )); then
      SETTLE_WAIT_S=$(( $(date +%s) - SETTLE_T0 ))
      bench_log_settle thanos 100% \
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
    bench_log_settle thanos unknown \
      "stage=compaction-idle compactions_total=${TOTAL:-unknown} populating=${POPULATING:-unknown} checkpointing=$CHECKPOINTING quiet_s=$QUIET_S waited_s=$SETTLE_WAIT_S"
  fi
done
if (( SETTLE_WAIT_S >= SETTLE_MAX_S )) && [[ "$SETTLE_MAX_S" -gt 0 ]]; then
  SETTLE_CAPPED=1
  bench_log_settle thanos unknown "stage=compaction-idle capped=true waited_s=$SETTLE_WAIT_S"
fi
COMPACTIONS_AT_QUERY="${COMPACT_TOTAL:-}"

TSDB_BYTES="$(du -sb "$DATADIR/tsdb" 2>/dev/null | awk '{print $1}')"
[[ -z "$TSDB_BYTES" ]] && TSDB_BYTES=0
grep -cE 'WAL checkpoint complete' "$DATADIR/prometheus.log" >&2 || true
echo "[exp] wal_gib=$(du -s -BG "$DATADIR/tsdb/wal" | cut -f1) tsdb_bytes=$TSDB_BYTES" >&2
echo "[exp] done" >&2
exit 0

if [[ "$FRONTEND" == "1" ]]; then
  echo "[thanos] running queries (query-frontend :$FRONTEND_PORT -> query :$QUERY_PORT -> sidecar StoreAPI)" >&2
else
  echo "[thanos] running queries (query :$QUERY_PORT -> sidecar StoreAPI)" >&2
fi
Q_JSON="$DATADIR/${SYSTEM//-/_}_queries.json"
echo "Thanos:"
bench_run_true_cold_queries \
  stop_thanos_topology start_thanos_topology \
  "http://127.0.0.1:$API_PORT/api/v1" "$SYSTEM" "$MACHINE" \
  "$DATASET_DIR/manifest.json" "$SHIFT_S" "$DATADIR" "$Q_JSON"

OUT="$RESULTS_DIR/$MACHINE.json"
python3 - "$LOAD_JSON" "$Q_JSON" "$OUT" "$TSDB_BYTES" "$MACHINE" "$DATASET_DIR/manifest.json" "thanos-$VERSION" "$THANOS_BIN_URL" "$(bench_run_date_iso)" "$SETTLE_WAIT_S" "$HEAD_MIN_AT_QUERY" "$SETTLE_CAPPED" "$COMPACTIONS_AT_QUERY" "$SETTLE_SKIPPED" "$PROMQL_ENGINE" "$PROM_VERSION" "$STORE_SAMPLES_LIMIT" "$STORE_RESPONSE_TIMEOUT" "$FRONTEND_PORT" "$SPLIT_INTERVAL" "$MAX_QUERY_PARALLELISM" "$SYSTEM" "$FRONTEND" <<PY
import json, sys
(load_p, q_p, out_p, tsdb_b, machine, manifest_p, version, bin_url, run_date,
 settle_s, head_min, settle_capped, compactions, settle_skipped,
 promql_engine, prom_version, store_samples_limit,
 store_response_timeout, frontend_port, split_interval,
 max_query_parallelism, system, frontend) = sys.argv[1:24]
load = json.load(open(load_p))
q = json.load(open(q_p))
manifest = json.load(open(manifest_p))
res = {
    "backend": system,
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
        "note": "Thanos (sidecar topology) size is the ingest Prometheus's live TSDB dir (WAL + head chunks + blocks); the sidecar adds no storage of its own and no object storage is configured.",
    },
    "topology": {
        "ingest": f"prometheus {prom_version} remote-write receiver (same posture as the prometheus adapter)",
        "store": "thanos sidecar StoreAPI over the live Prometheus TSDB (no objstore)",
        "query": "thanos query over sidecar StoreAPI gRPC",
        "promql_engine": promql_engine,
        "store_request_samples_limit": int(store_samples_limit or 0),
        "store_response_timeout": store_response_timeout,
        "partial_response": False,
    },
    "settle": {
        "strategy": "head_drain + compaction_idle",
        "wait_s": int(settle_s or 0),
        "settle_wait_s": int(settle_s or 0),
        "skipped": settle_skipped == "1",
        "capped": settle_capped == "1",
        "head_min_time_ms_at_query": int(head_min) if head_min else None,
        "compactions_total_at_query": int(compactions) if compactions else None,
        "note": "post-load wait for the ingest Prometheus's head to drain to steady-state span, then for block compaction to go idle (populating=0, no WAL checkpoint in progress, compactions_total flat for the quiet window), before queries; identical posture and cap to the prometheus adapter",
    },
    "storage_accounting": "prom_live_tsdb_dir",
    "time_shift_s": q.get("time_shift"),
    "query_posture": q["query_posture"],
    "query_lifecycle": q["query_lifecycle"],
    "queries": q["queries"],
}
if frontend == "1":
    res["topology"].update({
        "query_frontend": f"thanos query-frontend on :{frontend_port} (downstream thanos query; no response cache)",
        "query_range_split_interval": split_interval,
        "query_range_max_query_parallelism": int(max_query_parallelism or 0),
        "query_range_align_range_with_step": False,
        "query_range_request_downsampled": False,
    })
json.dump(res, open(out_p, "w"), indent=2, sort_keys=True)
open(out_p, "a").write("\n")
print(f"Load time: {load['load_time_s']:.3f}")
print(f"Data size: {int(tsdb_b or 0)}")
PY

bench_attach_host "$OUT"
echo "[thanos] wrote $OUT" >&2
