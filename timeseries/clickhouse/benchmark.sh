#!/usr/bin/env bash
# ClickHouse TimeSeries adapter + PromQL via prometheus_api_v1.
#
# Boots a ClickHouse server, creates default.bench, loads via remote-write,
# settles, and queries.
#
# Env knobs:
#   BENCH_CH_BINARY          path to clickhouse binary (default: .bin/clickhouse,
#                            then clickhouse on PATH)
#   BENCH_TIME_SHIFT_S       seconds added to sample + query times (default 0)
#   BENCH_CH_HTTP_PORT       local HTTP port, default 18123
#   BENCH_CH_TCP_PORT        local TCP port, default 19000
#   BENCH_LOAD_CONNECTIONS   parallel remote-write connections (default: host CPUs)
#   BENCH_FRAMES_PER_REQUEST source frames batched into each request (default 8)
#   BENCH_MACHINE            machine label for the results file (default: hostname)
#   BENCH_LOAD_ONLY          1 to exit after the timed load (parallelism sweeps)
#   BENCH_SETTLE             0 to skip the post-load settle (OPTIMIZE FINAL +
#                            merge drain + wait for the removal of inactive
#                            parts) and query the just-ingested backlog
#   BENCH_SETTLE_QUERY_ONLY  1 to settle a kept dataset before query-only runs
#   BENCH_CH_INACTIVE_PARTS_MAX_S
#                            limit in seconds for the wait for the removal of
#                            inactive parts (default 1800)
#   BENCH_KEEP               1 to keep the temp server dir for inspection
#   BENCH_QUERY_ONLY         1 to skip table creation + load and rerun queries
#                            against a kept server dir; requires BENCH_DATA_DIR
#                            and the same BENCH_TIME_SHIFT_S as the original
#                            load. Load stats are reused from the kept run's
#                            load.json
#   BENCH_DATA_DIR           kept server dir from a previous BENCH_KEEP=1 run
#   BENCH_CH_BINARY_URL      immutable run provenance for the supplied binary
#   BENCH_CH_BINARY_SHA512   SHA-512 of the supplied binary
#   BENCH_CH_GIT_HASH        ClickHouse source revision of the supplied binary
#
# Threads and memory are ClickHouse server defaults.
set -euo pipefail

CHDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$CHDIR/.." && pwd)"
# shellcheck source=../lib/bench_common.sh
source "$ROOT/lib/bench_common.sh"
DATASET_DIR="${BENCH_DATASET_DIR:-$ROOT/dataset}"
RESULTS_DIR="$(bench_results_dir clickhouse)"

BIN="${BENCH_CH_BINARY:-}"
BIN_SOURCE="BENCH_CH_BINARY"
if [[ -z "$BIN" ]]; then
  if [[ -f "$ROOT/.bin/clickhouse" && -x "$ROOT/.bin/clickhouse" ]]; then
    BIN="$ROOT/.bin/clickhouse"
    BIN_SOURCE=".bin cache (https://builds.clickhouse.com/master/)"
  else
    BIN="$(command -v clickhouse || true)"
    BIN_SOURCE="PATH"
  fi
fi
HTTP_PORT="${BENCH_CH_HTTP_PORT:-18123}"
TCP_PORT="${BENCH_CH_TCP_PORT:-19000}"
CH_CONNS="${BENCH_LOAD_CONNECTIONS:-$(bench_host_cpus)}"
FRAMES_PER_REQUEST="${BENCH_FRAMES_PER_REQUEST:-8}"
SHIFT_S="${BENCH_TIME_SHIFT_S:-0}"
SHIFT_MS=$(( SHIFT_S * 1000 ))
RW_VERSION=1
MACHINE="${BENCH_MACHINE:-$(hostname -s 2>/dev/null || echo local)}"
CH_DB="default"
CH_TABLE="bench"

if [[ -z "$BIN" || ! -x "$BIN" ]]; then
  echo "ERROR: ClickHouse binary not found/executable: ${BIN:-<none>}" >&2
  echo "       Fetch master: mkdir -p .bin && curl -fSL -o .bin/clickhouse \"https://builds.clickhouse.com/master/aarch64/clickhouse?t=\$(date +%s)\"" >&2
  echo "       On x86_64, use amd64 in that URL." >&2
  echo "       Or set BENCH_CH_BINARY to a build that supports TimeSeries + prometheus_api_v1." >&2
  exit 2
fi
BENCH_CH_GIT_HASH="$(bench_clickhouse_git_hash "$BIN")"
if [[ ! -f "$DATASET_DIR/manifest.json" ]]; then
  echo "ERROR: dataset not found in $DATASET_DIR (run generate.py first)" >&2
  exit 2
fi

bench_assert_no_peers

QUERY_ONLY="${BENCH_QUERY_ONLY:-0}"
if [[ "$QUERY_ONLY" == "1" ]]; then
  WORK="${BENCH_DATA_DIR:?BENCH_QUERY_ONLY=1 requires BENCH_DATA_DIR (kept server dir from a previous run)}"
  if [[ ! -f "$WORK/load.json" ]]; then
    echo "ERROR: $WORK has no load.json (not a kept run dir)" >&2
    exit 2
  fi
else
  WORK="$(bench_mktemp_data timeseries-ch)"
fi
mkdir -p "$WORK/tmp" "$WORK/user_files" "$WORK/format_schemas" "$RESULTS_DIR"
SERVER_PID=""
cleanup() {
  local status=$?
  [[ -n "$SERVER_PID" ]] && kill "$SERVER_PID" 2>/dev/null || true
  [[ -n "$SERVER_PID" ]] && wait "$SERVER_PID" 2>/dev/null || true
  bench_log_failure "$status" "$WORK"
  if [[ "${BENCH_KEEP:-0}" == "1" || "$QUERY_ONLY" == "1" ]]; then
    echo "[clickhouse] kept server dir: $WORK" >&2
  else
    rm -rf "$WORK"
  fi
}
trap cleanup EXIT

chc() {
  "$BIN" client --host 127.0.0.1 --port "$TCP_PORT" "$@"
}

sed -e "s|@@DATA_DIR@@|$WORK|g" \
    -e "s|@@HTTP_PORT@@|$HTTP_PORT|g" \
    -e "s|@@TCP_PORT@@|$TCP_PORT|g" \
    "$CHDIR/config/config.xml" > "$WORK/config.xml"
cp "$CHDIR/config/users.xml" "$WORK/users.xml"
CH_VERSION="$("$BIN" --version 2>/dev/null | head -1)"

stop_clickhouse() {
  local pid="$SERVER_PID"
  [[ -n "$pid" ]] || { echo "ERROR: ClickHouse PID is empty" >&2; return 1; }
  kill -0 "$pid" 2>/dev/null || {
    bench_note_topology_death ClickHouse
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
  echo "ERROR: ClickHouse did not stop" >&2
  return 1
}

start_clickhouse() {
  local ready=0
  echo "[clickhouse] starting server ($CH_VERSION): prometheus_api_v1 on :$HTTP_PORT/prometheus/api/v1 (server-default threads)" >&2
  "$BIN" server --config-file="$WORK/config.xml" >/dev/null 2>&1 &
  SERVER_PID=$!
  for _ in $(seq 1 2400); do
    if curl -fsS "http://127.0.0.1:$HTTP_PORT/ping" 2>/dev/null | grep -q "Ok"; then ready=1; break; fi
    if ! kill -0 "$SERVER_PID" 2>/dev/null; then
      echo "ERROR: server process died during startup; tail of log:" >&2
      tail -n 40 "$WORK/clickhouse-server.err.log" >&2 || true
      return 3
    fi
    sleep 0.5
  done
  [[ "$ready" == "1" ]] || {
    echo "ERROR: server not ready on :$HTTP_PORT" >&2
    tail -n 40 "$WORK/clickhouse-server.err.log" >&2 || true
    return 3
  }
}

start_clickhouse

WRITE_URL="http://127.0.0.1:$HTTP_PORT/prometheus/api/v1/write?async_insert=1"
QUERY_BASE="http://127.0.0.1:$HTTP_PORT/prometheus/api/v1"

LOAD_JSON="$WORK/load.json"
if [[ "$QUERY_ONLY" == "1" ]]; then
  echo "[clickhouse] BENCH_QUERY_ONLY=1: reusing loaded tables in $WORK (load stats from its load.json)" >&2
else
  echo "[clickhouse] creating tables" >&2
  chc --multiquery < "$CHDIR/create.sql"

  echo "[clickhouse] loading dataset (remote-write v$RW_VERSION -> $WRITE_URL, shift=${SHIFT_S}s, connections=$CH_CONNS, frames_per_request=$FRAMES_PER_REQUEST)" >&2
  bench_loader \
    --dataset-dir "$DATASET_DIR" \
    --write-url "$WRITE_URL" \
    --connections "$CH_CONNS" \
    --frames-per-request "$FRAMES_PER_REQUEST" \
    --remote-write-version "$RW_VERSION" \
    --time-shift-ms "$SHIFT_MS" > "$LOAD_JSON"
fi

if [[ "${BENCH_LOAD_ONLY:-0}" == "1" ]]; then
  echo "[clickhouse] BENCH_LOAD_ONLY=1: skipping queries/results" >&2
  cat "$LOAD_JSON"
  exit 0
fi

sleep 2

SETTLE_WAIT_S=0
SETTLE_SKIPPED=1
SETTLE_CAPPED=0
if [[ "${BENCH_SETTLE:-1}" == "1" && ( "$QUERY_ONLY" != "1" || "${BENCH_SETTLE_QUERY_ONLY:-0}" == "1" ) ]]; then
  SETTLE_SKIPPED=0
  SETTLE_T0="$(date +%s)"
  bench_log_settle clickhouse 0% "stage=merge-drain"
  drain_all() {
    local active waited next_log=0
    while true; do
      active="$(chc --query 'SELECT count() FROM system.merges')"
      [[ "$active" == "0" ]] && break
      waited=$(( $(date +%s) - SETTLE_T0 ))
      if (( waited >= next_log )); then
        bench_log_settle clickhouse unknown \
          "stage=merge-drain active_merges=$active waited_s=$waited"
        next_log=$(( waited + 60 ))
      fi
      sleep 5
    done
  }
  drain_all
  mapfile -t SETTLE_TABLES < <(chc --query "SELECT name FROM system.tables WHERE database='$CH_DB' AND name LIKE '.inner_id.%' AND name IN (SELECT table FROM system.parts WHERE active AND database='$CH_DB') ORDER BY name FORMAT TSV")
  SETTLE_TABLE_COUNT="${#SETTLE_TABLES[@]}"
  SETTLE_TABLE_DONE=0
  for itbl in "${SETTLE_TABLES[@]}"; do
    bench_log_settle clickhouse unknown \
      "stage=optimize-final table=$CH_DB.$itbl status=started"
    bench_optimize_final "$CH_DB" "$itbl" chc drain_all
    SETTLE_TABLE_DONE=$(( SETTLE_TABLE_DONE + 1 ))
    bench_log_settle_stage clickhouse "$(( SETTLE_TABLE_DONE * 100 / SETTLE_TABLE_COUNT ))%" \
      "stage=optimize-final tables_completed=$SETTLE_TABLE_DONE tables_total=$SETTLE_TABLE_COUNT"
  done
  drain_all
  BAD_PARTS="$(chc --query "SELECT table, partition_id, count() FROM system.parts WHERE active AND database='$CH_DB' AND table LIKE '.inner_id.%' GROUP BY table, partition_id HAVING count() > 1 FORMAT TSV")"
  if [[ -n "$BAD_PARTS" ]]; then
    echo "ERROR: settle did not converge to one part per inner-table partition:" >&2
    echo "$BAD_PARTS" >&2
    exit 3
  fi
fi

BENCH_RECENTS_JSON="{}"
bench_recents_trim "$CH_DB" chc

if [[ "${BENCH_SETTLE:-1}" == "1" ]]; then
  bench_wait_inactive_parts "$CH_DB" chc "${BENCH_CH_INACTIVE_PARTS_MAX_S:-1800}"
  SETTLE_CAPPED="$BENCH_INACTIVE_PARTS_CAPPED"
  SETTLE_WAIT_S="$BENCH_INACTIVE_PARTS_WAIT_S"
fi
if [[ "$SETTLE_SKIPPED" == "0" ]]; then
  SETTLE_WAIT_S=$(( $(date +%s) - SETTLE_T0 ))
  bench_log_settle clickhouse 100% \
    "stage=complete layout=one-part-per-partition inactive_parts=$BENCH_INACTIVE_PARTS waited_s=$SETTLE_WAIT_S"
fi

table_stats_at() {
  local tbl="$CH_TABLE"
  local uuid
  uuid="$(chc --query "SELECT toString(uuid) FROM system.tables WHERE database='$CH_DB' AND name='$tbl'")"
  [[ -z "$uuid" ]] && { printf '0\t0\t0\n'; return; }
  chc --query "SELECT toUInt64(coalesce(sum(bytes_on_disk),0)), count(), toUInt64(coalesce(sum(rows),0)) FROM system.parts WHERE active AND database='$CH_DB' AND endsWith(table, '$uuid') FORMAT TSV"
}

IFS=$'\t' read -r BENCH_BYTES BENCH_PARTS BENCH_ROWS < <(table_stats_at)
RUNNING_MERGES="$(chc --query "SELECT count() FROM system.merges" 2>/dev/null || echo 0)"

echo "[clickhouse] running queries" >&2
Q_JSON="$WORK/ch_queries.json"
echo "ClickHouse:"
bench_run_true_cold_queries \
  stop_clickhouse start_clickhouse "$QUERY_BASE" clickhouse \
  "$MACHINE" "$DATASET_DIR/manifest.json" "$SHIFT_S" "$WORK" "$Q_JSON"

OUT="$RESULTS_DIR/$MACHINE.json"
python3 - "$LOAD_JSON" "$Q_JSON" "$OUT" "$BENCH_BYTES" "$MACHINE" \
  "$DATASET_DIR/manifest.json" "$BIN" "$CH_VERSION" "$BIN_SOURCE" "$(bench_run_date_iso)" \
  "$BENCH_PARTS" "$BENCH_ROWS" "$RUNNING_MERGES" "$SETTLE_WAIT_S" "$SETTLE_SKIPPED" \
  "${BENCH_CH_BINARY_URL:-}" "${BENCH_CH_BINARY_SHA512:-}" "${BENCH_CH_GIT_HASH:-}" \
  "${BENCH_RECENTS_JSON}" "$SETTLE_CAPPED" <<'PY'
import json, os, sys
(load_p, q_p, out_p, bench_b, machine, manifest_p, binary, version, bin_source,
 run_date, bench_parts, bench_rows, running_merges, settle_s, settle_skipped,
 binary_url, binary_sha512, git_hash, recents_json, settle_capped) = sys.argv[1:21]
load = json.load(open(load_p))
q = json.load(open(q_p))
manifest = json.load(open(manifest_p))
try:
    recents = json.loads(recents_json) if recents_json else {}
except json.JSONDecodeError:
    recents = {}
logical = load["total_samples"]
detail = {
    "active_parts_at_query": int(bench_parts or 0),
    "parts_rows": int(bench_rows or 0),
    "running_merges_at_query": int(running_merges or 0),
    "note": "ClickHouse size is sum(bytes_on_disk) of active parts for TimeSeries inner tables; part/merge counts are a snapshot taken when queries start.",
}
res = {
    "backend": "clickhouse",
    "date": run_date,
    "version": version,
    "binary": binary,
    "binary_source": bin_source,
    "binary_url": binary_url or None,
    "binary_sha512": binary_sha512 or None,
    "git_hash": git_hash or None,
    "contains_clickhouse_pr_115688": os.environ.get("BENCH_CH_CONTAINS_PR_115688") == "1",
    "machine": machine,
    "scale": manifest.get("scale"),
    "scale_size": manifest.get("scale_size"),
    "days": manifest.get("days"),
    "total_samples": logical,
    "load_time_s": load["load_time_s"],
    "samples_per_sec": load["samples_per_sec"],
    "loader": load,
    "data_size_bytes": int(bench_b or 0),
    "data_size_detail": detail,
    "settle": {
        "strategy": "optimize_table_final",
        "wait_s": int(settle_s or 0),
        "skipped": settle_skipped == "1",
        "capped": settle_capped == "1",
        "note": "Drain post-ingest background merges, then OPTIMIZE TABLE ... FINAL (optimize_throw_if_noop=1) on every non-empty TimeSeries inner table, drain again, drop recents partitions whose max_time is strictly below newest-minus-345600, verify exactly one active part per remaining inner-table partition, and wait until system.parts has no inactive parts, before storage accounting and queries.",
        "recents": recents,
    },
    "storage_accounting": "ch_parts_bytes",
    "api": "prometheus_api_v1",
    "time_travel": os.environ.get("BENCH_TIME_TRAVEL") == "1",
    "time_shift_s": q.get("time_shift"),
    "query_posture": q["query_posture"],
    "query_lifecycle": q["query_lifecycle"],
    "queries": q["queries"],
}
json.dump(res, open(out_p, "w"), indent=2, sort_keys=True)
open(out_p, "a").write("\n")
print(f"Load time: {load['load_time_s']:.3f}")
print(f"Data size: {int(bench_b or 0)}")
PY

bench_attach_host "$OUT"
echo "[clickhouse] wrote $OUT" >&2
