#!/usr/bin/env bash
# Elasticsearch adapter (single node, TSDS + native Prometheus remote-write
# ingest + native PromQL HTTP API). Remote write is generally available in
# Elasticsearch 9.5.
#
# Env knobs:
#   BENCH_ES_VERSION        default 9.6.0
#   BENCH_REMOTE_WRITE_VERSION  1 or 2 (default 1; Elasticsearch advertises v1 only)
#   BENCH_ES_PORT           HTTP listen port (default 19200)
#   BENCH_ES_TRANSPORT_PORT transport port (default 19300)
#   BENCH_TIME_SHIFT_S      shared shift (seconds)
#   BENCH_MACHINE           results label
#   BENCH_LOAD_ONLY         1 to exit after the timed load (parallelism sweeps)
#   BENCH_SETTLE            0 to skip the post-load settle (_forcemerge)
#   BENCH_ES_SETTLE_MAX_S   settle wait cap in seconds (default 86400)
#   BENCH_KEEP              1 to keep data dir
# Ingest tuning knobs (defaults are the tuned values; see README):
#   BENCH_ES_REQ_CHUNKS     requests each connection's frame is split into
#                           (loadgen --requests-per-frame)
#   BENCH_ES_PROTOBUF_CAP   http.max_protobuf_content_length (default 64mb)
#   BENCH_ES_EXPANDED_CAP   http.max_protobuf_expanded_content_length
#                           (default 1tb, i.e. the 9.6 guard is off)
#   BENCH_ES_PRESSURE_LIMIT indexing_pressure.memory.limit
#   BENCH_ES_INDEX_BUFFER   indices.memory.index_buffer_size
#   BENCH_ES_TARGET_DOCS_PER_SHARD  Elastic 200M-docs guidance (default)
#   BENCH_ES_DOCS_PER_SHARD alias for BENCH_ES_TARGET_DOCS_PER_SHARD
#   BENCH_ES_SHARDS_PER_CPU CPU cap on primaries (default 4)
#   BENCH_ES_MAX_SHARDS     hard cap on primaries (default 512)
#   BENCH_ES_FLUSH_THRESHOLD index.translog.flush_threshold_size during load
# Query tuning knobs (see README "Query-phase knobs"):
#   BENCH_ES_TS_TRUNCATION  esql.query.timeseries_result_truncation_default_size
#                           (implicit row limit on _prometheus query plans)
#   BENCH_ES_HEAP           fixed JVM heap (-Xms/-Xmx) for the QUERY phase.
#                           Default: 75% of RAM capped at 30g on hosts with
#                           at most 64 GiB; 50% of RAM on larger hosts. The
#                           load and settle always run at auto sizing.
#   BENCH_QUERY_ONLY        1 to skip setup + load and rerun queries against a
#                           kept data dir; requires BENCH_DATA_DIR and the same
#                           BENCH_TIME_SHIFT_S as the original load. Load stats
#                           are reused from the kept run's load.json
#   BENCH_DATA_DIR          kept data dir from a previous BENCH_KEEP=1 run
set -euo pipefail

PDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$PDIR/.." && pwd)"
# shellcheck source=../lib/bench_common.sh
source "$ROOT/lib/bench_common.sh"

DATASET_DIR="${BENCH_DATASET_DIR:-$ROOT/dataset}"
RESULTS_DIR="$(bench_results_dir elasticsearch)"
VERSION="${BENCH_ES_VERSION:-9.6.0}"
PORT="${BENCH_ES_PORT:-19200}"
TRANSPORT_PORT="${BENCH_ES_TRANSPORT_PORT:-19300}"
HOST_CPUS="$(bench_host_cpus)"
# Half the host cores. The 64mb protobuf cap keeps the per-request
# indexing-pressure reservation small enough for this count on XXL.
CONNS="${BENCH_LOAD_CONNECTIONS:-$(bench_half_cpus)}"
# Ingest tuning knobs. The receiver turns one remote-write request into one
# bulk and reserves the FULL protobuf cap against the indexing-pressure
# budget while a request body streams in, so request size, cap, and pressure
# budget must be sized together (see README).
#
# Requests-per-frame defaults to 2: at 1, a 30-day load on the 32 GB class
# OOM-killed the server 64 minutes in. The heap dump's dominator was
# in-flight remote-write work retained end-to-end (7.1 GB of pending shard
# bulks in Transport$ResponseHandlers + 2.6 GB of IndexRequests, ~10 GB of a
# 15.3 GB heap) — the whole-frame requests kept the heap above the 95%
# real-memory breaker (79 ingest 429s) until an allocation failed. Each
# connection posts its chunks sequentially, so 2 halves the in-flight bytes;
# throughput measured equal at 1 and 2 in the ingest sweeps (see README).
REQ_CHUNKS="${BENCH_ES_REQ_CHUNKS:-2}"
PROTOBUF_CAP="${BENCH_ES_PROTOBUF_CAP:-64mb}"
# 9.6.0 added a per-request cap on the documents a remote-write request
# expands into (default 100mb, summed IndexRequest RAM). Every sample becomes
# one document carrying its series' labels, so a ~15 MB request at M already
# expands past 100 MB (413). Effectively off, as in 9.5; heap is still guarded
# by REQ_CHUNKS and the indexing-pressure budget.
EXPANDED_CAP="${BENCH_ES_EXPANDED_CAP:-1tb}"
PRESSURE_LIMIT="${BENCH_ES_PRESSURE_LIMIT:-40%}"
INDEX_BUFFER="${BENCH_ES_INDEX_BUFFER:-25%}"
DOCS_PER_SHARD="${BENCH_ES_TARGET_DOCS_PER_SHARD:-${BENCH_ES_DOCS_PER_SHARD:-200000000}}"
SHARDS_PER_CPU="${BENCH_ES_SHARDS_PER_CPU:-4}"
MAX_SHARDS="${BENCH_ES_MAX_SHARDS:-512}"
FLUSH_THRESHOLD="${BENCH_ES_FLUSH_THRESHOLD:-2gb}"
TS_TRUNCATION="${BENCH_ES_TS_TRUNCATION:-10000000}"
# Query-phase heap only. Load and settle stay on distribution auto-sizing so
# Lucene merge re-reads can use the page cache. See elasticsearch/sizing.py.
if [[ -z "${BENCH_ES_HEAP:-}" ]]; then
  MEM_KB="$(awk '/^MemTotal:/{print $2}' /proc/meminfo 2>/dev/null || echo 0)"
  HEAP="$(python3 "$PDIR/sizing.py" heap "$MEM_KB")"
else
  HEAP="$BENCH_ES_HEAP"
fi
SHIFT_S="${BENCH_TIME_SHIFT_S:-0}"
SHIFT_MS=$(( SHIFT_S * 1000 ))
RW_VERSION="$(bench_remote_write_version 1)"
MACHINE="${BENCH_MACHINE:-$(hostname -s 2>/dev/null || echo local)}"
# Remote-write into the dataset-scoped endpoint writes this data stream.
DS="metrics-bench.prometheus-default"

if [[ ! -f "$DATASET_DIR/manifest.json" ]]; then
  echo "ERROR: dataset not found in $DATASET_DIR (run generate.py first)" >&2
  exit 2
fi
bench_assert_no_peers

LINUX_GNUARCH="$(bench_linux_arch gnu)"
BIN_URL="https://artifacts.elastic.co/downloads/elasticsearch/elasticsearch-$VERSION-$LINUX_GNUARCH.tar.gz"
ES_HOME="$(bench_fetch_tarball_tree \
  "$BIN_URL" \
  "elasticsearch-$VERSION")"

QUERY_ONLY="${BENCH_QUERY_ONLY:-0}"
if [[ "$QUERY_ONLY" == "1" ]]; then
  WORK="${BENCH_DATA_DIR:?BENCH_QUERY_ONLY=1 requires BENCH_DATA_DIR (kept data dir from a previous run)}"
  if [[ ! -f "$WORK/load.json" ]]; then
    echo "ERROR: $WORK has no load.json (not a kept run dir)" >&2
    exit 2
  fi
else
  WORK="$(bench_mktemp_data timeseries-es)"
fi
mkdir -p "$WORK/data" "$WORK/logs" "$RESULTS_DIR"

# Elastic Important System Configuration floors. mmap of large indices needs
# vm.max_map_count >= 262144; the process also needs nofile >= 65535 and
# nproc >= 4096. Cloud-init runs as root, so raise them here before dropping
# to ubuntu. On hosts without that access, warn and continue (dev mode).
MAPS="$(sysctl -n vm.max_map_count 2>/dev/null || echo 0)"
if [[ "$MAPS" -lt 262144 ]]; then
  if [[ "$EUID" -eq 0 ]]; then
    sysctl -w vm.max_map_count=262144 >/dev/null
  else
    sudo -n sysctl -w vm.max_map_count=262144 >/dev/null 2>&1 \
      || echo "[elasticsearch] WARNING: vm.max_map_count=$MAPS (<262144) and no passwordless sudo to raise it" >&2
  fi
fi
if [[ "$EUID" -eq 0 ]]; then
  ulimit -n 65535
  ulimit -u 4096
  printf '%s\n' \
    'ubuntu soft nofile 65535' \
    'ubuntu hard nofile 65535' \
    'ubuntu soft nproc 4096' \
    'ubuntu hard nproc 4096' \
    > /etc/security/limits.d/99-clockbench-elasticsearch.conf
else
  ulimit -n 65535 2>/dev/null \
    || echo "[elasticsearch] WARNING: cannot raise nofile to 65535 (soft=$(ulimit -Sn) hard=$(ulimit -Hn))" >&2
  ulimit -u 4096 2>/dev/null \
    || echo "[elasticsearch] WARNING: cannot raise nproc to 4096 (soft=$(ulimit -Su) hard=$(ulimit -Hu))" >&2
fi

# Fresh per-run config dir: the distribution's defaults (jvm.options, log4j2)
# plus our rewritten elasticsearch.yml. The heap drop-in (see HEAP above) is
# written here only for query-only reruns, which boot straight into the query
# phase; a full run loads and settles at auto sizing and swaps the heap in
# via a restart afterwards.
rm -rf "$WORK/config"
cp -a "$ES_HOME/config" "$WORK/config"
sed -e "s|@@HTTP_PORT@@|$PORT|" \
    -e "s|@@TRANSPORT_PORT@@|$TRANSPORT_PORT|" \
    -e "s|@@WORK_DIR@@|$WORK|g" \
    -e "s|@@PROTOBUF_CAP@@|$PROTOBUF_CAP|" \
    -e "s|@@EXPANDED_CAP@@|$EXPANDED_CAP|" \
    -e "s|@@PRESSURE_LIMIT@@|$PRESSURE_LIMIT|" \
    -e "s|@@INDEX_BUFFER@@|$INDEX_BUFFER|" \
    -e "s|@@TS_TRUNCATION@@|$TS_TRUNCATION|" \
    "$PDIR/config/elasticsearch.yml" > "$WORK/config/elasticsearch.yml"
if [[ "$HEAP" != "auto" && "$QUERY_ONLY" == "1" ]]; then
  mkdir -p "$WORK/config/jvm.options.d"
  printf -- '-Xms%s\n-Xmx%s\n' "$HEAP" "$HEAP" \
    > "$WORK/config/jvm.options.d/clockbench-heap.options"
fi

ES_RUN_AS=()
if [[ "$EUID" -eq 0 ]]; then
  id -u ubuntu >/dev/null 2>&1 || {
    echo "ERROR: Elasticsearch cannot run as root and user ubuntu does not exist" >&2
    exit 3
  }
  if command -v setpriv >/dev/null 2>&1; then
    ES_RUN_AS=(setpriv --reuid=ubuntu --regid=ubuntu --init-groups)
  else
    ES_RUN_AS=(sudo -n -u ubuntu)
  fi
fi

SERVER_PID=""
cleanup() {
  local status=$?
  if [[ -n "$SERVER_PID" ]]; then
    kill "$SERVER_PID" >/dev/null 2>&1 || true
    # Daemonized ES is not our child; poll instead of wait.
    for _ in $(seq 1 60); do kill -0 "$SERVER_PID" 2>/dev/null || break; sleep 1; done
    kill -9 "$SERVER_PID" >/dev/null 2>&1 || true
  fi
  rm -f "$WORK/es.pid"
  bench_log_failure "$status" "$WORK"
  if [[ "${BENCH_KEEP:-0}" == "1" || "$QUERY_ONLY" == "1" ]]; then
    # Query-only reruns never delete the dir: it belongs to the original run.
    echo "[elasticsearch] kept data dir: $WORK" >&2
  else
    rm -rf "$WORK" 2>/dev/null || true
  fi
  return 0
}
trap cleanup EXIT

# Start the daemonized server and wait for cluster health yellow. Startup
# takes ~20-60s cold; a (re)start over a loaded dir also recovers shards
# first, which can take minutes after a bulk load. Sets SERVER_PID.
start_es() {
  local tries="$1" ready=0 code stale_pid candidate
  echo "[elasticsearch] starting elasticsearch $VERSION (native single node, whole machine)" >&2
  SERVER_PID=""
  if [[ -e "$WORK/es.pid" ]]; then
    stale_pid="$(<"$WORK/es.pid")"
    if [[ "$stale_pid" =~ ^[0-9]+$ ]] && kill -0 "$stale_pid" 2>/dev/null; then
      echo "ERROR: Elasticsearch pidfile references live process $stale_pid" >&2
      return 3
    fi
    rm -f "$WORK/es.pid"
  fi
  if [[ "$EUID" -eq 0 ]]; then
    chown -R ubuntu:ubuntu "$WORK"
  fi
  if ! "${ES_RUN_AS[@]}" env ES_PATH_CONF="$WORK/config" "$ES_HOME/bin/elasticsearch" -d -p "$WORK/es.pid" \
    > "$WORK/es-start.log" 2>&1; then
    rm -f "$WORK/es.pid"
    echo "ERROR: Elasticsearch daemon launch failed; logs:" >&2
    tail -n 60 "$WORK/es-start.log" "$WORK/logs/clockbench.log" >&2 2>/dev/null || true
    return 3
  fi
  for _ in $(seq 1 "$tries"); do
    if [[ -z "$SERVER_PID" && -s "$WORK/es.pid" ]]; then
      candidate="$(<"$WORK/es.pid")"
      if [[ ! "$candidate" =~ ^[0-9]+$ ]]; then
        echo "ERROR: Elasticsearch wrote an invalid pidfile" >&2
        rm -f "$WORK/es.pid"
        return 3
      fi
      SERVER_PID="$candidate"
      if [[ "$EUID" -eq 0 ]]; then
        prlimit --pid "$SERVER_PID" --nofile=65535:65535 --nproc=4096:4096 >/dev/null 2>&1 || true
      fi
    fi
    code="$(curl -s -o /dev/null -w '%{http_code}' \
      "http://127.0.0.1:$PORT/_cluster/health?wait_for_status=yellow&timeout=1s" 2>/dev/null || true)"
    if [[ "$code" == "200" && -n "$SERVER_PID" ]] && kill -0 "$SERVER_PID" 2>/dev/null; then
      ready=1
      break
    fi
    if [[ -n "$SERVER_PID" ]] && ! kill -0 "$SERVER_PID" 2>/dev/null; then
      echo "ERROR: elasticsearch exited during startup; logs:" >&2
      tail -n 60 "$WORK/es-start.log" "$WORK/logs/clockbench.log" >&2 2>/dev/null || true
      return 3
    fi
    sleep 0.5
  done
  [[ "$ready" == "1" ]] || {
    echo "ERROR: elasticsearch not ready on :$PORT" >&2
    tail -n 60 "$WORK/es-start.log" "$WORK/logs/clockbench.log" >&2 2>/dev/null || true
    return 3
  }
  return 0
}

# Graceful stop (daemonized ES is not our child; poll instead of wait).
stop_es() {
  local pid="$SERVER_PID"
  [[ -n "$pid" ]] || { echo "ERROR: Elasticsearch PID is empty" >&2; return 1; }
  kill -0 "$pid" 2>/dev/null || {
    bench_note_topology_death Elasticsearch
    SERVER_PID=""
    rm -f "$WORK/es.pid"
    return 0
  }
  kill "$pid" || return 1
  for _ in $(seq 1 240); do
    kill -0 "$pid" 2>/dev/null || break
    sleep 1
  done
  if kill -0 "$pid" 2>/dev/null; then
    echo "ERROR: Elasticsearch did not stop" >&2
    return 1
  fi
  SERVER_PID=""
  rm -f "$WORK/es.pid"
}

start_es_query() {
  start_es 2400
}

READY_TRIES=360
[[ "$QUERY_ONLY" == "1" ]] && READY_TRIES=2400
start_es "$READY_TRIES"

WRITE_URL="http://127.0.0.1:$PORT/_prometheus/metrics/bench/api/v1/write"
QUERY_BASE="http://127.0.0.1:$PORT/_prometheus/api/v1"
ES_BASE="http://127.0.0.1:$PORT"

python3 "$PDIR/telemetry.py" host "$WORK/host-before.json"
python3 "$PDIR/telemetry.py" es "$ES_BASE" "$WORK/es-before.json"

LOAD_JSON="$WORK/load.json"
TOTAL_SAMPLES="$(python3 -c "import json;print(json.load(open('$DATASET_DIR/manifest.json'))['total_samples'])")"
SHARDS="$(python3 "$PDIR/sizing.py" shards "$TOTAL_SAMPLES" "$DOCS_PER_SHARD" "$SHARDS_PER_CPU" "$MAX_SHARDS" "$HOST_CPUS")"
if [[ "$QUERY_ONLY" == "1" ]]; then
  echo "[elasticsearch] BENCH_QUERY_ONLY=1: reusing loaded data in $WORK (load stats from its load.json)" >&2
  python3 "$PDIR/telemetry.py" index "$ES_BASE" "$DS" "$WORK/index-snap.json"
else
  # TSDS backfill setup: the auto-created remote-write data stream only
  # accepts samples within index.look_back_time (default 2h, max 7d), so a
  # multi-week historical dataset would be rejected. Use the documented TSDS
  # backfill pattern: an index template that reuses the built-in
  # metrics-*.prometheus-* component stack but pins explicit
  # index.time_series.start_time / end_time bracketing the shifted dataset
  # window, then create the data stream before loading.
  echo "[elasticsearch] creating TSDS backfill template + data stream $DS" >&2
  python3 - "http://127.0.0.1:$PORT" "$DS" "$DATASET_DIR/manifest.json" "$SHIFT_S" \
    "$DOCS_PER_SHARD" "$FLUSH_THRESHOLD" "$SHARDS" <<'PY'
import json, sys, time, urllib.request
from datetime import datetime, timezone

base, ds, manifest_p, shift_s = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
docs_per_shard, flush_threshold = int(sys.argv[5]), sys.argv[6]
shards = int(sys.argv[7])

def req(method, path, body=None):
    r = urllib.request.Request(
        base + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(r) as resp:
        return json.loads(resp.read() or b"{}")

manifest = json.load(open(manifest_p))
iso = lambda t: datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
# Margin on both sides: jittered timestamps sit within seconds of the nominal
# window, but an out-of-bounds sample is a hard indexing failure.
start_iso = iso(manifest["start_unix"] + shift_s - 86400)
end_iso = iso(manifest["end_unix"] + shift_s + 2 * 86400)

# The node reports ready before x-pack's template registries finish
# installing the built-in templates; poll for the Prometheus one.
builtin = None
for _ in range(120):
    for t in req("GET", "/_index_template")["index_templates"]:
        if "metrics-*.prometheus-*" in t["index_template"].get("index_patterns", []):
            builtin = t["index_template"]
            break
    if builtin is not None:
        break
    time.sleep(1)
if builtin is None:
    sys.exit("ERROR: built-in metrics-*.prometheus-* index template not found "
             "(is the Prometheus plugin available in this ES build?)")

# Clone the built-in template's whole body (its own settings carry
# index.mode: time_series; the mappings come via composed_of), then pin the
# explicit backfill window on top.
tpl_body = builtin.get("template") or {}
idx = tpl_body.setdefault("settings", {}).setdefault("index", {})
idx.setdefault("time_series", {})["start_time"] = start_iso
idx["time_series"]["end_time"] = end_iso

# Sharding: every sample is one document and Lucene hard-caps a shard at
# ~2.147B docs. Primaries follow Elastic's 200M-docs guidance until the
# host CPU cap (default 4 shards per vCPU) or BENCH_ES_MAX_SHARDS binds.
# Single-node, so replicas stay 0.
idx["number_of_shards"] = shards
idx["number_of_replicas"] = 0

# Bulk-load posture from the official "Tune for indexing speed" guide:
# refresh disabled and async translog for the duration of the load. Both are
# restored to steady-state defaults after the load, before storage accounting
# and the query phase.
idx["refresh_interval"] = "-1"
idx["translog"] = {"durability": "async", "sync_interval": "30s",
                   "flush_threshold_size": flush_threshold}

tpl = {
    # Narrower pattern + higher priority: overrides the built-in template for
    # the bench data stream only, keeping its mappings via composed_of.
    "index_patterns": ["metrics-bench.prometheus-*"],
    "priority": int(builtin.get("priority", 200)) + 100,
    "composed_of": builtin.get("composed_of", []),
    "data_stream": builtin.get("data_stream", {}),
    "template": tpl_body,
}
if "ignore_missing_component_templates" in builtin:
    tpl["ignore_missing_component_templates"] = builtin["ignore_missing_component_templates"]

req("PUT", "/_index_template/clockbench-bench-prometheus", tpl)
req("PUT", "/_data_stream/" + ds)

# Wait for every primary shard of the new backing index to allocate before
# loading. The shard count scales with the dataset (one per ~docs_per_shard),
# so a large size creates many primaries; the parallel loader's first bulk
# POST otherwise races their allocation and the whole load aborts on the
# first unassigned shard. Replicas are 0, so green == all primaries active.
health = {}
for _ in range(600):
    health = req("GET", "/_cluster/health/" + ds
                 + "?wait_for_status=green&wait_for_no_relocating_shards=true"
                   "&timeout=5s")
    if (not health.get("timed_out", True)
            and health.get("status") == "green"
            and health.get("active_shards", 0) >= shards
            and health.get("unassigned_shards", 1) == 0):
        break
    time.sleep(1)
else:
    sys.exit(f"ERROR: data stream {ds} backing index did not reach green "
             f"with all {shards} primary shards active (last health: "
             f"{json.dumps(health)})")

print(f"[elasticsearch] TSDS window: {start_iso} .. {end_iso}, "
      f"shards={shards} (all primaries active)", file=sys.stderr)
PY

  echo "[elasticsearch] loading dataset (remote-write -> /_prometheus/metrics/bench/api/v1/write, shift=${SHIFT_S}s, connections=$CONNS, requests_per_frame=$REQ_CHUNKS)" >&2
  bench_loader \
    --dataset-dir "$DATASET_DIR" \
    --write-url "$WRITE_URL" \
    --connections "$CONNS" \
    --requests-per-frame "$REQ_CHUNKS" \
    --remote-write-version "$RW_VERSION" \
    --time-shift-ms "$SHIFT_MS" > "$LOAD_JSON"
  python3 "$PDIR/telemetry.py" host "$WORK/host-after.json"
  python3 "$PDIR/telemetry.py" es "$ES_BASE" "$WORK/es-after.json"
  python3 "$PDIR/telemetry.py" index "$ES_BASE" "$DS" "$WORK/index-snap.json"
fi

if [[ "${BENCH_LOAD_ONLY:-0}" == "1" ]]; then
  echo "[elasticsearch] BENCH_LOAD_ONLY=1: skipping queries/results" >&2
  cat "$LOAD_JSON"
  exit 0
fi

if [[ "$QUERY_ONLY" != "1" ]]; then
  # Drop the bulk-load posture (refresh disabled, async translog) back to
  # steady-state defaults, then make everything searchable and persist the
  # translog before measuring storage; background segment merging continues
  # at server defaults.
  echo "[elasticsearch] restore steady-state settings, refresh + flush before queries" >&2
  curl -s -X PUT -H 'Content-Type: application/json' \
    "http://127.0.0.1:$PORT/$DS/_settings" \
    -d '{"index":{"refresh_interval":null,"translog.durability":null,"translog.sync_interval":null,"translog.flush_threshold_size":null}}' \
    >/dev/null
  curl -s -X POST "http://127.0.0.1:$PORT/$DS/_refresh" >/dev/null
  curl -s -X POST "http://127.0.0.1:$PORT/$DS/_flush" >/dev/null
fi

# Settle: force-merge every shard down to one segment before the query phase
# so every system is measured over fully compacted storage (see README.md).
# Submitted as a task so the long merge is
# observable and capped. BENCH_SETTLE=0 skips; a kept dir rerun was already
# settled by its original run.
SETTLE_WAIT_S=0
SETTLE_SKIPPED=1
SETTLE_CAPPED=0
if [[ "${BENCH_SETTLE:-1}" == "1" && "$QUERY_ONLY" != "1" ]]; then
  SETTLE_SKIPPED=0
  SETTLE_MAX_S="${BENCH_ES_SETTLE_MAX_S:-86400}"
  SETTLE_T0="$(date +%s)"
  TASK="$(curl -s -X POST \
    "http://127.0.0.1:$PORT/$DS/_forcemerge?max_num_segments=1&wait_for_completion=false" \
    | python3 -c 'import json,sys;print((json.load(sys.stdin) or {}).get("task",""))' 2>/dev/null || true)"
  if [[ -z "$TASK" ]]; then
    echo "[elasticsearch] WARNING: _forcemerge task submission failed; skipping settle" >&2
    SETTLE_SKIPPED=1
  else
    bench_log_settle elasticsearch 0% "stage=force-merge task=$TASK cap_s=$SETTLE_MAX_S"
    while true; do
      DONE="$(curl -s "http://127.0.0.1:$PORT/_tasks/$TASK" \
        | python3 -c 'import json,sys;print(str((json.load(sys.stdin) or {}).get("completed",False)).lower())' 2>/dev/null || echo false)"
      SETTLE_WAIT_S=$(( $(date +%s) - SETTLE_T0 ))
      if [[ "$DONE" == "true" ]]; then
        bench_log_settle elasticsearch 100% "stage=force-merge task=$TASK waited_s=$SETTLE_WAIT_S"
        break
      fi
      if (( SETTLE_WAIT_S >= SETTLE_MAX_S )); then
        SETTLE_CAPPED=1
        bench_log_settle elasticsearch unknown \
          "stage=force-merge task=$TASK capped=true waited_s=$SETTLE_WAIT_S"
        break
      fi
      if (( SETTLE_WAIT_S % 300 < 15 )); then
        bench_log_settle elasticsearch unknown \
          "stage=force-merge task=$TASK completed=false waited_s=$SETTLE_WAIT_S"
      fi
      sleep 15
    done
    curl -s -X POST "http://127.0.0.1:$PORT/$DS/_refresh" >/dev/null
  fi
fi

# Query-phase heap swap (see HEAP above): the load and settle ran at the
# distribution's auto-sized heap to keep the page cache large; the heavy
# 24h/30d PROMQL aggregations need the bigger heap. Shards are flushed and
# settled, so recovery is quick. The true-cold coordinator drops host caches
# after every query-phase restart.
if [[ "$QUERY_ONLY" != "1" && "$HEAP" != "auto" ]]; then
  echo "[elasticsearch] restarting with query-phase heap $HEAP" >&2
  stop_es
  mkdir -p "$WORK/config/jvm.options.d"
  printf -- '-Xms%s\n-Xmx%s\n' "$HEAP" "$HEAP" \
    > "$WORK/config/jvm.options.d/clockbench-heap.options"
  start_es 2400
fi

DATA_BYTES="$(du -sb "$WORK/data" 2>/dev/null | awk '{print $1}')" || true
[[ -z "$DATA_BYTES" ]] && DATA_BYTES=0
# Index-level snapshot (docs / Lucene store bytes / segment count) — the ES
# analogue of the ClickHouse parts snapshot.
curl -s "http://127.0.0.1:$PORT/$DS/_stats/docs,store,segments" \
  > "$WORK/ds_stats.json" 2>/dev/null || echo '{}' > "$WORK/ds_stats.json"

echo "[elasticsearch] running queries" >&2
Q_JSON="$WORK/es_queries.json"
echo "Elasticsearch:"
bench_run_true_cold_queries \
  stop_es start_es_query "$QUERY_BASE" elasticsearch "$MACHINE" \
  "$DATASET_DIR/manifest.json" "$SHIFT_S" "$WORK" "$Q_JSON"

OUT="$RESULTS_DIR/$MACHINE.json"
python3 - "$LOAD_JSON" "$Q_JSON" "$OUT" "$DATA_BYTES" "$MACHINE" "$DATASET_DIR/manifest.json" "elasticsearch-$VERSION" "$BIN_URL" "$(bench_run_date_iso)" "$WORK/ds_stats.json" "$SETTLE_WAIT_S" "$SETTLE_SKIPPED" "$SETTLE_CAPPED" \
  "$WORK/host-before.json" "$WORK/host-after.json" "$WORK/es-before.json" "$WORK/es-after.json" "$WORK/index-snap.json" \
  "$HEAP" "$PROTOBUF_CAP" "$EXPANDED_CAP" "$CONNS" "$REQ_CHUNKS" "$DOCS_PER_SHARD" "$SHARDS_PER_CPU" "$MAX_SHARDS" "$SHARDS" "$HOST_CPUS" "$PDIR/telemetry.py" <<'PY'
import json, sys, importlib.util
(load_p, q_p, out_p, data_b, machine, manifest_p, version, bin_url, run_date,
 stats_p, settle_s, settle_skipped, settle_capped,
 host_b_p, host_a_p, es_b_p, es_a_p, index_p,
 heap, protobuf_cap, expanded_cap, conns, req_chunks, docs_per_shard, shards_per_cpu,
 max_shards, shards, host_cpus, telem_py) = sys.argv[1:30]
spec = importlib.util.spec_from_file_location("es_telem", telem_py)
telem = importlib.util.module_from_spec(spec)
spec.loader.exec_module(telem)

def loadj(p):
    try:
        return json.load(open(p))
    except Exception:
        return {}

load = json.load(open(load_p))
q = json.load(open(q_p))
manifest = json.load(open(manifest_p))
stats = loadj(stats_p)
host_b, host_a = loadj(host_b_p), loadj(host_a_p)
es_b, es_a = loadj(es_b_p), loadj(es_a_p)
index_snap = loadj(index_p)
prim = (stats.get("_all") or {}).get("primaries", {}) if isinstance(stats, dict) else {}
write = (load.get("write") or {}) if isinstance(load, dict) else {}
ds_doc = (index_snap.get("data_stream") or {})
settings_doc = (index_snap.get("settings") or {})
docs_indexed = (prim.get("docs") or {}).get("count")
accepted = load.get("total_samples")
failure_docs = telem.failure_store_docs(ds_doc)
routing = telem.dimensions_routing(settings_doc)
res = {
    "backend": "elasticsearch",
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
        "store_bytes": (prim.get("store") or {}).get("size_in_bytes"),
        "docs": docs_indexed,
        "segments_at_query": (prim.get("segments") or {}).get("count"),
        "failure_store_docs": failure_docs,
        "accepted_samples": accepted,
        "docs_match_accepted": docs_indexed == accepted,
        "note": "du of the node data dir (Lucene segments + translog); store_bytes/docs/segments from the data stream's _stats primaries.",
    },
    "elasticsearch_settings": {
        "query_heap": heap,
        "protobuf_cap": protobuf_cap,
        "expanded_cap": expanded_cap,
        "connections": int(conns),
        "requests_per_frame": int(req_chunks),
        "target_docs_per_shard": int(docs_per_shard),
        "shards_per_cpu": int(shards_per_cpu),
        "max_shards": int(max_shards),
        "number_of_shards": int(shards),
        "host_cpus": int(host_cpus),
        "dimensions_routing": routing,
        "template": index_snap.get("template"),
    },
    "ingest_telemetry": {
        "host_cpu": telem.cpu_delta(host_b, host_a),
        "elasticsearch": telem.es_delta(es_b, es_a),
        "loader_retries": write.get("retries"),
        "loader_responses_429": write.get("responses_429"),
        "loader_responses_5xx": write.get("responses_5xx"),
        "shard_post_s": load.get("shard_post_s"),
    },
    "settle": {
        "strategy": "forcemerge_1_segment",
        "wait_s": int(settle_s or 0),
        "skipped": settle_skipped == "1",
        "capped": settle_capped == "1",
        "note": "_forcemerge?max_num_segments=1 on the data stream (task-polled) then _refresh, before storage accounting and queries.",
    },
    "storage_accounting": "es_data_dir",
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
echo "[elasticsearch] wrote $OUT" >&2
