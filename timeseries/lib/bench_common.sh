#!/usr/bin/env bash
# Shared helpers for the timeseries benchmark (sourced by run.sh / adapters).
# adapters). Do not execute directly.
#
# Every system runs as a native binary on a dedicated machine and gets the
# whole machine. There are no container layers and no CPU / memory caps.

# shellcheck source=lib/bench_clock.sh
source "$(dirname "${BASH_SOURCE[0]}")/bench_clock.sh"

bench_host_cpus() {
  local n
  n="$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN 2>/dev/null || echo 1)"
  [[ -n "$n" && "$n" -ge 1 ]] || n=1
  echo "$n"
}

# Native release-asset architecture for the current host.
# go: linux-amd64 | linux-arm64
# gnu: linux-x86_64 | linux-aarch64
bench_linux_arch() {
  local flavor="${1:-go}"
  local m
  m="$(uname -m)"
  case "$m" in
    x86_64|amd64)
      case "$flavor" in
        go) echo linux-amd64 ;;
        gnu) echo linux-x86_64 ;;
        *)
          echo "ERROR: unknown arch flavor $flavor" >&2
          return 2
          ;;
      esac
      ;;
    aarch64|arm64)
      case "$flavor" in
        go) echo linux-arm64 ;;
        gnu) echo linux-aarch64 ;;
        *)
          echo "ERROR: unknown arch flavor $flavor" >&2
          return 2
          ;;
      esac
      ;;
    *)
      echo "ERROR: unsupported host architecture $m" >&2
      return 2
      ;;
  esac
}

bench_half_cpus() {
  local n half
  n="$(bench_host_cpus)"
  half=$(( (n + 1) / 2 ))
  [[ "$half" -ge 1 ]] || half=1
  echo "$half"
}

bench_quarter_cpus() {
  local n q
  n="$(bench_host_cpus)"
  q=$(( n / 4 ))
  [[ "$q" -ge 1 ]] || q=1
  echo "$q"
}

bench_size_letter() {
  local dataset_dir="${1:-}"
  if [[ -n "${BENCH_SIZE:-}" ]]; then
    echo "$BENCH_SIZE"
  elif [[ -n "${BENCH_SIZE_PATH:-}" ]]; then
    echo "$BENCH_SIZE_PATH"
  elif [[ -n "$dataset_dir" && -f "$dataset_dir/manifest.json" ]]; then
    python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("scale_size") or "")' "$dataset_dir/manifest.json"
  fi
}

# ClickHouse source revision of a resolved binary. BENCH_CH_GIT_HASH overrides.
bench_clickhouse_git_hash() {
  local bin="${1:?}"
  if [[ -n "${BENCH_CH_GIT_HASH:-}" ]]; then
    printf '%s\n' "$BENCH_CH_GIT_HASH"
    return 0
  fi
  "$bin" local --query "SELECT value FROM system.build_options WHERE name = 'GIT_HASH'" | tr -d '\r'
}

bench_single_host_load_connections() {
  case "${1^^}" in
    XXL) echo 8 ;;
    *) bench_quarter_cpus ;;
  esac
}

bench_single_host_load_pace_ms() {
  case "${1^^}" in
    XXL) echo 8000 ;;
    *) echo 0 ;;
  esac
}

# One Prometheus thread writes the blocks, collects the head and checkpoints the
# WAL. At XL a full-speed load brings a two-hour block every 33 s, which is all
# the time that thread needs. Once it falls behind, the head grows until the
# memory is full. These two defaults keep it ahead: a short pause per frame, and
# a WAL that checkpoints do not have to decompress.
bench_prometheus_load_pace_ms() {
  case "${1^^}" in
    XL) echo 150 ;;
    *) bench_single_host_load_pace_ms "$1" ;;
  esac
}

bench_prometheus_wal_compression() {
  case "${1^^}" in
    XL) echo 0 ;;
    *) echo 1 ;;
  esac
}

bench_single_host_query_timeout() {
  case "${1^^}" in
    XXL) echo 2h ;;
    *) echo 30m ;;
  esac
}

bench_single_host_query_max_samples() {
  case "${1^^}" in
    XXL) echo 20000000000 ;;
    *) echo 5000000000 ;;
  esac
}

bench_single_host_settle_max_s() {
  case "${1^^}" in
    XXL) echo 21600 ;;
    *) echo 10800 ;;
  esac
}

# Whether Prometheus is writing a WAL checkpoint, from its /metrics on stdin.
# The compactor writes it between the head and the block compactions, so
# compactions_total stays flat while blocks still wait to be merged. Prometheus
# cannot interrupt a checkpoint, so a stop waits for it as well. Every
# checkpoint that starts ends as a WAL truncation or as a failure.
bench_prometheus_checkpointing() {
  awk '
    $1 == "prometheus_tsdb_checkpoint_creations_total" { started = $2 }
    $1 == "prometheus_tsdb_checkpoint_creations_failed_total" { ended += $2 }
    $1 == "prometheus_tsdb_wal_truncate_duration_seconds_count" { ended += $2 }
    END { exit !(started > ended) }'
}

# Create a run-local directory for adapter data.
# Parent is BENCH_DATA_PARENT when set (EC2 data volume at /mnt/timeseries),
# otherwise /var/tmp/timeseries so local runs survive /tmp cleanup on reboot.
bench_mktemp_data() {
  local prefix="${1:?}"
  local parent="${BENCH_DATA_PARENT:-/var/tmp/timeseries}"
  mkdir -p "$parent"
  mktemp -d "${parent}/${prefix}.XXXXXX"
}

# Show why an adapter failed. Its cleanup deletes the data directory, and the
# machine goes away after it, so the end of the server logs is printed here.
# earlyoom asks a process to stop when the memory runs low, which looks like a
# normal shutdown in the log of the server; only the journal names it.
# usage: bench_log_failure <exit status> <directory with the server logs>
bench_log_failure() {
  local status="$1" dir="$2" log
  [[ "$status" != "0" ]] || return 0
  {
    for log in "$dir"/*.log "$dir"/logs/*.log; do
      [[ -s "$log" ]] || continue
      echo "== exit status $status; end of ${log##*/} =="
      tail -n "${BENCH_FAILURE_LOG_LINES:-200}" "$log" | cut -c1-2000
    done
    if command -v journalctl >/dev/null; then
      echo "== exit status $status; earlyoom and the kernel OOM killer =="
      journalctl -u earlyoom --no-pager -n 50
      journalctl -k --no-pager | grep -iE 'out of memory|oom-kill' | tail -n 20
    fi
  } >&2 || true
  return 0
}

# Parallel frame-generation workers (POST timing still excludes gen).
BENCH_GEN_WORKERS="${BENCH_GEN_WORKERS:-$(bench_half_cpus)}"

# Parallel load connections (series are sharded round-robin across them).
# Empty = per-adapter default; each system saturates at a different
# concurrency (see the adapter READMEs). Set to force one value everywhere.
BENCH_LOAD_CONNECTIONS="${BENCH_LOAD_CONNECTIONS:-}"

bench_timestamp_utc() {
  date -u +%Y-%m-%dT%H:%M:%SZ
}

bench_log_settle() {
  local backend="$1" progress="$2"
  shift 2
  echo "[$(bench_timestamp_utc)] [$backend] settle progress=$progress $*" >&2
}

bench_log_settle_stage() {
  local backend="$1" stage_progress="$2"
  shift 2
  bench_log_settle "$backend" unknown "stage_progress=$stage_progress $*"
}

bench_progress_between() {
  local start="$1" current="$2" target="$3" progress
  if [[ ! "$start" =~ ^-?[0-9]+$ || ! "$current" =~ ^-?[0-9]+$ || ! "$target" =~ ^-?[0-9]+$ || "$target" -le "$start" ]]; then
    echo unknown
    return
  fi
  progress=$(( (current - start) * 100 / (target - start) ))
  (( progress < 0 )) && progress=0
  (( progress > 100 )) && progress=100
  echo "${progress}%"
}

bench_progress_remaining() {
  local initial="$1" current="$2" progress
  if [[ ! "$initial" =~ ^[0-9]+$ || ! "$current" =~ ^[0-9]+$ || "$initial" -eq 0 ]]; then
    echo unknown
    return
  fi
  progress=$(( (initial - current) * 100 / initial ))
  (( progress < 0 )) && progress=0
  (( progress > 100 )) && progress=100
  echo "${progress}%"
}

# Ports the adapters listen on (used by the peer guard).
BENCH_PROM_PORT="${BENCH_PROM_PORT:-19090}"
BENCH_MIMIR_PORT="${BENCH_MIMIR_PORT:-19009}"
BENCH_CORTEX_PORT="${BENCH_CORTEX_PORT:-19008}"
BENCH_VM_PORT="${BENCH_VM_PORT:-18428}"
BENCH_VMINSERT_PORT="${BENCH_VMINSERT_PORT:-18480}"
BENCH_VMSELECT_PORT="${BENCH_VMSELECT_PORT:-18481}"
BENCH_VMSTORAGE_PORT="${BENCH_VMSTORAGE_PORT:-18482}"
BENCH_CH_HTTP_PORT="${BENCH_CH_HTTP_PORT:-18123}"
BENCH_ES_PORT="${BENCH_ES_PORT:-19200}"
BENCH_THANOS_RW_PORT="${BENCH_THANOS_RW_PORT:-19291}"

bench_assert_no_peers() {
  # Refuse to start if another bench server is still listening.
  local port
  command -v ss >/dev/null 2>&1 || return 0
  for port in "$BENCH_PROM_PORT" "$BENCH_MIMIR_PORT" "$BENCH_CORTEX_PORT" \
    "$BENCH_VM_PORT" "$BENCH_VMINSERT_PORT" "$BENCH_VMSELECT_PORT" \
    "$BENCH_VMSTORAGE_PORT" "$BENCH_CH_HTTP_PORT" "$BENCH_ES_PORT" \
    "$BENCH_THANOS_RW_PORT"; do
    if ss -ltn "( sport = :$port )" 2>/dev/null | grep -q ":$port"; then
      echo "ERROR: port $port still listening (leftover bench server). One system at a time." >&2
      return 1
    fi
  done
  return 0
}

# --- Native server binaries -------------------------------------------------
# Pinned release binaries are downloaded once into <repo>/.bin and reused.

bench_bin_dir() {
  local root
  root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  echo "$root/.bin"
}

bench_fetch_file() {
  # bench_fetch_file <url> <dest-basename>: download a raw binary (cached).
  # The fetch helpers download under the real time (bench_with_real_clock), so
  # TLS certificates verify even when the adapter runs under time travel; every
  # adapter fetches before it starts its servers.
  local url="$1" dest
  dest="$(bench_bin_dir)/$2"
  if [[ ! -x "$dest" ]]; then
    mkdir -p "$(dirname "$dest")"
    echo "[bench] fetching $url" >&2
    bench_with_real_clock curl -fsSL --retry 5 --retry-delay 5 -o "$dest.part" "$url"
    chmod +x "$dest.part"
    mv "$dest.part" "$dest"
  fi
  echo "$dest"
}

bench_fetch_tarball_binary() {
  # bench_fetch_tarball_binary <url> <member-path> <dest-basename>:
  # download a release tarball and extract one member (cached).
  local url="$1" member="$2" dest tmp
  dest="$(bench_bin_dir)/$3"
  if [[ ! -x "$dest" ]]; then
    mkdir -p "$(dirname "$dest")"
    tmp="$(mktemp -d)"
    echo "[bench] fetching $url" >&2
    bench_with_real_clock curl -fsSL --retry 5 --retry-delay 5 -o "$tmp/pkg.tar.gz" "$url"
    tar -xzf "$tmp/pkg.tar.gz" -C "$tmp" "$member"
    chmod +x "$tmp/$member"
    mv "$tmp/$member" "$dest"
    rm -rf "$tmp"
  fi
  echo "$dest"
}

bench_fetch_tarball_tree() {
  # bench_fetch_tarball_tree <url> <top-level-dir>: download a release tarball
  # and extract the whole distribution tree (cached). Echoes the extracted
  # directory. For systems that ship as a directory (bin/ + lib/ + bundled
  # runtime) rather than a single static binary.
  local url="$1" top="$2" dest tmp
  dest="$(bench_bin_dir)/$top"
  if [[ ! -d "$dest" ]]; then
    mkdir -p "$(bench_bin_dir)"
    tmp="$(mktemp -d)"
    echo "[bench] fetching $url" >&2
    bench_with_real_clock curl -fsSL --retry 5 --retry-delay 5 -o "$tmp/pkg.tar.gz" "$url"
    tar -xzf "$tmp/pkg.tar.gz" -C "$tmp"
    if [[ ! -d "$tmp/$top" ]]; then
      echo "ERROR: tarball did not contain expected top-level dir $top" >&2
      rm -rf "$tmp"
      return 2
    fi
    mv "$tmp/$top" "$dest"
    rm -rf "$tmp"
  fi
  echo "$dest"
}

# Resolve Prometheus remote-write protocol version for bench_loader.
# $1 is the adapter default (1 or 2). BENCH_REMOTE_WRITE_VERSION overrides.
bench_remote_write_version() {
  local def="${1:?}"
  local v="${BENCH_REMOTE_WRITE_VERSION:-$def}"
  case "$v" in
    1|2) printf '%s\n' "$v" ;;
    *)
      echo "ERROR: BENCH_REMOTE_WRITE_VERSION must be 1 or 2, got $v" >&2
      return 2
      ;;
  esac
}

# For the systems that ingest through Prometheus. It takes a sample more than one
# hour behind the newest one as out of order, which costs memory and extra
# blocks, so the loader keeps its connections closer together than that. At a
# 15 s step (S, M, L) this allows 5 frames; at a 10 s step (XL, XXL) it allows
# the 8 frames of the loader's own bound, so nothing changes there. Mimir and
# Cortex keep the loader's bound: at M they do not load faster with this one.
BENCH_PROM_HEAD_MAX_SKEW_MIN="${BENCH_PROM_HEAD_MAX_SKEW_MIN:-45}"

bench_loader() {
  # Run the Go remote-write loader (loadgen/). The build is unconditional: an
  # up-to-date build is a no-op, and a checkout that outlives one run must never
  # generate a dataset from a binary older than loadgen/.
  local root
  root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  local bin="$root/loadgen/loadgen"
  echo "[bench] building Go loader: $bin" >&2
  if ! (cd "$root/loadgen" && go build -o loadgen .); then
    echo "ERROR: go build failed for loadgen/" >&2
    return 2
  fi
  "$bin" "$@"
}

bench_parse_systems() {
  # Echo space-separated system names from BENCH_SYSTEMS (comma or space separated).
  local raw="${BENCH_SYSTEMS:-prometheus,clickhouse,mimir,cortex,victoriametrics-single,victoriametrics-cluster,elasticsearch,thanos,thanos-query-frontend}"
  echo "$raw" | tr ',' ' ' | xargs
}

# --- Results layout -----------------------------------------------------------
# One result file per (system, size, run date, machine):
#   <repo>/<system>/results/<size>/<YYYYMMDD>/<machine>.json
# <size> is a letter (S/M/L/XL/XXL) or a bare integer for non-table scales.
# History accrues as new date directories; the aggregator picks the latest
# date per system for the leaderboard. BENCH_RUN_DATE pins one date across
# every leg of a run; BENCH_RESULTS_DIR overrides the directory entirely.

BENCH_RUN_DATE="${BENCH_RUN_DATE:-$(date -u +%Y%m%d)}"
export BENCH_RUN_DATE

bench_resolve_scale() {
  # Resolve BENCH_SCALE / BENCH_SIZE into SCALE_SIZE, SCALE_INT, SIZE_PATH.
  # Prints: SCALE_SIZE<TAB>SCALE_INT<TAB>SIZE_PATH
  local root
  root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  python3 "$root/lib/scale_size.py" resolve \
    ${BENCH_SCALE:+--scale "$BENCH_SCALE"} \
    ${BENCH_SIZE:+--size "$BENCH_SIZE"}
}

bench_results_dir() {
  # bench_results_dir <system>: echo (and create) the results dir for a system.
  local system="$1" root dir size_path
  root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  size_path="${BENCH_SIZE_PATH:-${BENCH_SIZE:-L}}"
  dir="${BENCH_RESULTS_DIR:-$root/$system/results/$size_path/$BENCH_RUN_DATE}"
  mkdir -p "$dir"
  echo "$dir"
}

bench_attach_host() {
  local path="$1" root
  [[ -n "$path" && -f "$path" ]] || return 0
  root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  (cd "$root" && python3 -m lib.host_hardware attach "$path")
}

bench_run_date_iso() {
  # YYYY-MM-DD form of BENCH_RUN_DATE for the result JSON's "date" field.
  echo "${BENCH_RUN_DATE:0:4}-${BENCH_RUN_DATE:4:2}-${BENCH_RUN_DATE:6:2}"
}

# --- True-cold query lifecycle -----------------------------------------------

bench_cache_snapshot() {
  if [[ -n "${BENCH_TOPOLOGY_CACHE_SNAPSHOT_HOOK:-}" ]]; then
    [[ -x "$BENCH_TOPOLOGY_CACHE_SNAPSHOT_HOOK" ]] || {
      echo "ERROR: BENCH_TOPOLOGY_CACHE_SNAPSHOT_HOOK is not executable: $BENCH_TOPOLOGY_CACHE_SNAPSHOT_HOOK" >&2
      return 4
    }
    "$BENCH_TOPOLOGY_CACHE_SNAPSHOT_HOOK"
    return
  fi
  python3 - /proc/meminfo <<'PY'
import json
import sys

values = {}
with open(sys.argv[1]) as f:
    for line in f:
        key, value = line.split(":", 1)
        if key in {"Cached", "SReclaimable", "Shmem"}:
            values[key.lower() + "_kb"] = int(value.split()[0])
print(json.dumps(values, sort_keys=True))
PY
}

bench_drop_caches() {
  if [[ -n "${BENCH_TOPOLOGY_CACHE_DROP_HOOK:-}" ]]; then
    [[ -x "$BENCH_TOPOLOGY_CACHE_DROP_HOOK" ]] || {
      echo "ERROR: BENCH_TOPOLOGY_CACHE_DROP_HOOK is not executable: $BENCH_TOPOLOGY_CACHE_DROP_HOOK" >&2
      return 4
    }
    "$BENCH_TOPOLOGY_CACHE_DROP_HOOK"
    return
  fi
  sudo -n sh -c 'echo 3 > /proc/sys/vm/drop_caches'
}

bench_sync() {
  if [[ -n "${BENCH_TOPOLOGY_SYNC_HOOK:-}" ]]; then
    [[ -x "$BENCH_TOPOLOGY_SYNC_HOOK" ]] || {
      echo "ERROR: BENCH_TOPOLOGY_SYNC_HOOK is not executable: $BENCH_TOPOLOGY_SYNC_HOOK" >&2
      return 4
    }
    "$BENCH_TOPOLOGY_SYNC_HOOK"
    return
  fi
  sync
}

bench_require_topology_action() {
  local phase="$1" action_fn="$2" query="$3"
  if ! "$action_fn"; then
    echo "ERROR: failed to $phase complete topology before query $query" >&2
    return 4
  fi
}

bench_require_executable_hook() {
  local env_name="$1"
  local path="${!env_name:-}"
  if [[ -z "$path" ]]; then
    return 0
  fi
  if [[ ! -f "$path" || ! -x "$path" ]]; then
    echo "ERROR: $env_name is set but is not an executable file: $path" >&2
    return 4
  fi
}

bench_run_executable_hook() {
  local env_name="$1"
  local path="${!env_name:-}"
  if [[ -z "$path" ]]; then
    return 0
  fi
  bench_require_executable_hook "$env_name" || return 4
  echo "[bench] running $env_name: $path" >&2
  if ! "$path"; then
    echo "ERROR: $env_name exited nonzero: $path" >&2
    return 4
  fi
}

bench_record_query_phase_hook() {
  local path="$1" phase="$2" env_name="$3" hook_path="$4" ran="$5"
  local exit_code="$6" query_index="$7" query="$8"
  python3 - "$path" "$phase" "$env_name" "$hook_path" "$ran" \
    "$exit_code" "$query_index" "$query" <<'PY'
import json
import os
import sys

(
    path,
    phase,
    env_name,
    hook_path,
    ran,
    exit_code,
    query_index,
    query,
) = sys.argv[1:]
record = {}
if os.path.exists(path):
    with open(path) as f:
        record = json.load(f)
entry = {
    "env": env_name,
    "exit_code": None if exit_code == "" else int(exit_code),
    "path": hook_path,
    "query": query,
    "query_index": int(query_index),
    "ran": ran == "1",
}
record[phase] = entry
with open(path, "w") as f:
    json.dump(record, f, indent=2, sort_keys=True)
    f.write("\n")
PY
}

# A topology process that has already exited is stopped. FAIRNESS.md records a
# query that exceeds the host's memory budget as an error rather than a missing
# measurement, so the run must continue: the query it died on carries its own
# error, and the next query starts a verified fresh topology. Adapters call
# this instead of failing, and the count lands in the lifecycle record.
bench_note_topology_death() {
  local what="$1"
  echo "WARN: $what already exited before the stop step" >&2
  BENCH_TOPOLOGY_DIED=$(( ${BENCH_TOPOLOGY_DIED:-0} + 1 ))
}

bench_stop_process() {
  local pid="$1" what="$2" stop_max_s="$3" tries
  [[ -n "$pid" ]] || {
    echo "ERROR: $what PID is empty" >&2
    return 1
  }
  [[ "$stop_max_s" =~ ^[0-9]+$ ]] || {
    echo "ERROR: stop timeout for $what must be a non-negative integer" >&2
    return 1
  }
  kill -0 "$pid" 2>/dev/null || {
    bench_note_topology_death "$what"
    wait "$pid" 2>/dev/null || true
    return 0
  }
  kill "$pid" || return 1
  tries=$((stop_max_s * 2))
  for _ in $(seq 1 "$tries"); do
    if ! kill -0 "$pid" 2>/dev/null; then
      wait "$pid" 2>/dev/null || true
      return 0
    fi
    sleep 0.5
  done
  echo "ERROR: $what did not stop within ${stop_max_s}s" >&2
  kill -KILL "$pid" 2>/dev/null || true
  wait "$pid" 2>/dev/null || true
  return 1
}

bench_append_query_lifecycle() {
  local path="$1" query="$2" index="$3" restart_ms="$4"
  local stopped_before="$5" stopped_after="$6" post_before="$7" post_after="$8"
  local deaths="$9"
  python3 - "$path" "$query" "$index" "$restart_ms" \
    "$stopped_before" "$stopped_after" "$post_before" "$post_after" "$deaths" <<'PY'
import json
import os
import sys

(path, query, index, restart_ms, stopped_before, stopped_after, post_before,
 post_after, deaths) = sys.argv[1:]
records = []
if os.path.exists(path):
    with open(path) as f:
        records = json.load(f)
records.append({
    "index": int(index),
    "query": query,
    "processes_dead_before_stop": int(deaths),
    "topology_stop_success": True,
    "cache_drop_success": True,
    "stopped_cache_drop_success": True,
    "stopped_cache_before": json.loads(stopped_before),
    "stopped_cache_after": json.loads(stopped_after),
    "restart_success": True,
    "restart_duration_ms": int(restart_ms),
    "post_restart_cache_drop_success": True,
    "post_restart_cache_before": json.loads(post_before),
    "post_restart_cache_after": json.loads(post_after),
})
with open(path, "w") as f:
    json.dump(records, f, indent=2, sort_keys=True)
    f.write("\n")
PY
}

bench_run_true_cold_queries() {
  # bench_run_true_cold_queries <stop-fn> <start-fn> <api-base> <backend>
  #   <machine> <manifest> <time-shift> <work-dir> <out-json> [query-csv]
  local stop_fn="$1" start_fn="$2" api_base="$3" backend="$4" machine="$5"
  local manifest="$6" time_shift="$7" work_dir="$8" out_json="$9"
  local selection="${10:-}" subset=0 suffix=""
  local root lifecycle stopped_before stopped_after post_before post_after
  local started_ns finished_ns restart_ms name index count deaths
  local hooks_json query_phase_started=0 end_hook_ran=0 true_cold_status=0
  local begin_env=BENCH_QUERY_PHASE_BEGIN_HOOK
  local end_env=BENCH_QUERY_PHASE_END_HOOK
  local -a names fragments merge_args merge_mode_args only_args requested
  root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  only_args=()
  if [[ -n "$selection" ]]; then
    subset=1
    suffix=".subset"
    IFS=',' read -r -a requested <<< "$selection"
    for name in "${requested[@]}"; do
      if [[ -n "$name" ]]; then
        only_args+=(--only "$name")
      fi
    done
    if [[ "${#only_args[@]}" -eq 0 ]]; then
      echo "ERROR: true-cold subset has no query names" >&2
      return 4
    fi
  fi
  mapfile -t names < <(
    python3 "$root/lib/query_runner.py" \
      --api-base "$api_base" \
      --queries "$root/queries.promql" \
      --manifest "$manifest" \
      "${only_args[@]}" \
      --list-names
  )
  count="${#names[@]}"
  if [[ "$subset" == "0" && "$count" -ne 40 ]]; then
    echo "ERROR: true-cold posture requires exactly 40 queries, found ${#names[@]}" >&2
    return 4
  fi
  if [[ "$subset" == "1" && "$count" -eq 0 ]]; then
    echo "ERROR: true-cold subset resolved to no queries" >&2
    return 4
  fi

  bench_require_executable_hook "$begin_env" || return 4
  bench_require_executable_hook "$end_env" || return 4

  lifecycle="$work_dir/query_lifecycle${suffix}.json"
  hooks_json="$work_dir/query_phase_hooks${suffix}.json"
  rm -f "$lifecycle" "$hooks_json"
  fragments=()
  index=0

  _true_cold_run_end_hook() {
    local hook_path="${!end_env:-}" hook_status=0
    if [[ "$query_phase_started" != "1" || "$end_hook_ran" == "1" ]]; then
      return 0
    fi
    end_hook_ran=1
    if bench_run_executable_hook "$end_env"; then
      hook_status=0
    else
      hook_status=$?
    fi
    if [[ -n "$hook_path" ]]; then
      bench_record_query_phase_hook \
        "$hooks_json" end "$end_env" "$hook_path" 1 \
        "$hook_status" "$index" "$name"
    fi
    if (( hook_status != 0 && true_cold_status == 0 )); then
      true_cold_status=$hook_status
    fi
    return 0
  }

  _true_cold_query_loop() {
    local fragment
    for name in "${names[@]}"; do
      index=$((index + 1))
      echo "[$backend] true-cold query $index/$count: $name" >&2
      BENCH_TOPOLOGY_DIED=0
      bench_require_topology_action stop "$stop_fn" "$name" || return 4
      deaths="$BENCH_TOPOLOGY_DIED"
      if ! bench_sync; then
        echo "ERROR: sync failed before query $name" >&2
        return 4
      fi
      if ! stopped_before="$(bench_cache_snapshot)"; then
        echo "ERROR: failed to read cache state before query $name" >&2
        return 4
      fi
      if ! bench_drop_caches; then
        echo "ERROR: failed to drop host caches before query $name" >&2
        return 4
      fi
      if ! stopped_after="$(bench_cache_snapshot)"; then
        echo "ERROR: failed to read cache state after query $name" >&2
        return 4
      fi
      started_ns="$(date +%s%N)"
      bench_require_topology_action restart "$start_fn" "$name" || return 4
      finished_ns="$(date +%s%N)"
      restart_ms=$(( (finished_ns - started_ns) / 1000000 ))
      if ! bench_sync; then
        echo "ERROR: sync failed after restart before query $name" >&2
        return 4
      fi
      if ! post_before="$(bench_cache_snapshot)"; then
        echo "ERROR: failed to read post-restart cache state before query $name" >&2
        return 4
      fi
      if ! bench_drop_caches; then
        echo "ERROR: failed to drop post-restart host caches before query $name" >&2
        return 4
      fi
      if ! post_after="$(bench_cache_snapshot)"; then
        echo "ERROR: failed to read post-restart cache state after query $name" >&2
        return 4
      fi

      if [[ "$index" -eq 1 ]]; then
        if [[ -n "${!begin_env:-}" ]]; then
          if bench_run_executable_hook "$begin_env"; then
            bench_record_query_phase_hook \
              "$hooks_json" begin "$begin_env" "${!begin_env}" 1 \
              0 "$index" "$name"
            query_phase_started=1
          else
            bench_record_query_phase_hook \
              "$hooks_json" begin "$begin_env" "${!begin_env}" 1 \
              4 "$index" "$name"
            return 4
          fi
        else
          query_phase_started=1
        fi
      fi

      fragment="$work_dir/query-fragment${suffix}-$(printf '%02d' "$index").json"
      python3 "$root/lib/query_runner.py" \
        --api-base "$api_base" \
        --queries "$root/queries.promql" \
        --manifest "$manifest" \
        --time-shift "$time_shift" \
        --backend "$backend" \
        --machine "$machine" \
        --only "$name" \
        --progress-index "$index" \
        --progress-total "$count" \
        --out "$fragment" || return 4
      fragments+=("$fragment")
      bench_append_query_lifecycle \
        "$lifecycle" "$name" "$index" "$restart_ms" \
        "$stopped_before" "$stopped_after" "$post_before" "$post_after" \
        "$deaths" || return 4
    done
  }

  _true_cold_query_loop || true_cold_status=$?
  _true_cold_run_end_hook
  if (( true_cold_status != 0 )); then
    return "$true_cold_status"
  fi

  merge_args=()
  merge_mode_args=()
  if [[ "$subset" == "1" ]]; then
    merge_mode_args+=(--merge-subset)
  fi
  for fragment in "${fragments[@]}"; do
    merge_args+=(--merge-fragment "$fragment")
  done
  if [[ -f "$hooks_json" ]]; then
    merge_mode_args+=(--instrumentation "$hooks_json")
  fi
  python3 "$root/lib/query_runner.py" \
    --api-base "$api_base" \
    --queries "$root/queries.promql" \
    --manifest "$manifest" \
    "${only_args[@]}" \
    "${merge_mode_args[@]}" \
    --lifecycle "$lifecycle" \
    --out "$out_json" \
    "${merge_args[@]}"
}

# Run OPTIMIZE ... FINAL on one table. ClickHouse refuses to assign the merge
# with CANNOT_ASSIGN_OPTIMIZE when no background merge on those parts finishes
# within lock_acquire_timeout_for_background_operations, so retry after draining.
# $1 = database, $2 = table, $3 = client function, $4 = merge drain function.
bench_optimize_final() {
  local db="$1" itbl="$2" chc_fn="${3:-chc}" drain_fn="${4:-}"
  local attempt=1 max_attempts="${BENCH_OPTIMIZE_MAX_ATTEMPTS:-120}" err rc
  err="$(mktemp)"
  while true; do
    rc=0
    "$chc_fn" --receive_timeout=86400 --send_timeout=86400 \
        --query "OPTIMIZE TABLE ${db}.\`${itbl}\` FINAL SETTINGS optimize_throw_if_noop=1" \
        2>"$err" || rc=$?
    if [[ "$rc" == "0" ]]; then
      rm -f "$err"
      return 0
    fi
    if ! grep -q 'CANNOT_ASSIGN_OPTIMIZE' "$err" || (( attempt >= max_attempts )); then
      cat "$err" >&2
      rm -f "$err"
      return "$rc"
    fi
    echo "[settle] OPTIMIZE ${db}.\`${itbl}\` FINAL not assigned while merges hold the parts (attempt ${attempt}/${max_attempts}); draining merges and retrying" >&2
    if [[ -n "$drain_fn" ]]; then
      "$drain_fn"
    else
      sleep 5
    fi
    attempt=$(( attempt + 1 ))
  done
}

# Drop recents partitions whose max_time is strictly below newest-minus-345600.
# $1 = database, $2 = clickhouse client function name (default chc).
# Sets BENCH_RECENTS_JSON. Fails if the recents inner table is missing or empty.
bench_recents_trim() {
  local db="$1"
  local chc_fn="${2:-chc}"
  local recents ttl=345600 dropped_csv="" newest pids pid min_ts max_ts rows parts
  recents="$("$chc_fn" --query "SELECT name FROM system.tables WHERE database = '${db}' AND name LIKE '.inner\\_id.recentsamples.%' LIMIT 1 FORMAT TSV")"
  recents="${recents//$'\r'/}"
  recents="${recents//$'\n'/}"
  if [[ -z "$recents" ]]; then
    echo "ERROR: no TimeSeries recents inner table in database ${db}" >&2
    return 3
  fi
  newest="$("$chc_fn" --query "SELECT max(max_time) FROM system.parts WHERE active AND database = '${db}' AND table = '${recents}' FORMAT TSV")"
  newest="${newest//$'\r'/}"
  if [[ -z "$newest" || "$newest" == "1970-01-01 00:00:00" ]]; then
    echo "ERROR: recents table ${db}.\`${recents}\` has no active parts" >&2
    return 3
  fi
  pids="$("$chc_fn" --query "SELECT partition_id FROM system.parts WHERE active AND database = '${db}' AND table = '${recents}' GROUP BY partition_id HAVING max(toUnixTimestamp(max_time)) < (SELECT max(toUnixTimestamp(max_time)) FROM system.parts WHERE active AND database = '${db}' AND table = '${recents}') - ${ttl} ORDER BY partition_id FORMAT TSV")"
  pids="${pids//$'\r'/}"
  if [[ -n "$pids" ]]; then
    while IFS= read -r pid; do
      [[ -z "$pid" ]] && continue
      echo "[recents] DROP PARTITION ID ${pid} on ${db}.\`${recents}\` (max_time strictly below newest-${ttl}s)" >&2
      "$chc_fn" --query "ALTER TABLE ${db}.\`${recents}\` DROP PARTITION ID '${pid}'"
      if [[ -n "$dropped_csv" ]]; then
        dropped_csv+=","
      fi
      dropped_csv+="\"${pid}\""
    done <<< "$pids"
  fi
  IFS=$'\t' read -r min_ts max_ts rows parts < <("$chc_fn" --query "SELECT min(min_time), max(max_time), toUInt64(coalesce(sum(rows),0)), toUInt64(uniqExact(partition_id)) FROM system.parts WHERE active AND database = '${db}' AND table = '${recents}' FORMAT TSV")
  rows="${rows:-0}"
  parts="${parts:-0}"
  if [[ "$rows" == "0" ]]; then
    echo "ERROR: recents table ${db}.\`${recents}\` is empty after TTL partition drop" >&2
    return 3
  fi
  BENCH_RECENTS_JSON="$(python3 -c 'import json,sys; print(json.dumps({"table":sys.argv[1],"min_time":sys.argv[2],"max_time":sys.argv[3],"rows":int(sys.argv[4]),"partitions":int(sys.argv[5]),"dropped_partition_ids":json.loads("["+sys.argv[6]+"]") if sys.argv[6] else []}))' "$recents" "$min_ts" "$max_ts" "$rows" "$parts" "$dropped_csv")"
}

# Wait until the server has removed its inactive parts. A merge or a partition
# drop leaves them on disk, and each restart loads them again in the background.
# $1 = database, $2 = clickhouse client function name (default chc),
# $3 = wait limit in seconds (default 1800).
# Sets BENCH_INACTIVE_PARTS, BENCH_INACTIVE_PARTS_WAIT_S and
# BENCH_INACTIVE_PARTS_CAPPED. Fails if the client call fails.
bench_wait_inactive_parts() {
  local db="$1" chc_fn="${2:-chc}" max_s="${3:-1800}"
  local t0 next_log=0
  BENCH_INACTIVE_PARTS=""
  BENCH_INACTIVE_PARTS_WAIT_S=0
  BENCH_INACTIVE_PARTS_CAPPED=0
  t0="$(date +%s)"
  while true; do
    if ! BENCH_INACTIVE_PARTS="$("$chc_fn" --query "SELECT count() FROM system.parts WHERE NOT active AND database = '${db}'")"; then
      echo "ERROR: cannot count the inactive parts of database ${db}" >&2
      return 3
    fi
    BENCH_INACTIVE_PARTS_WAIT_S=$(( $(date +%s) - t0 ))
    [[ "$BENCH_INACTIVE_PARTS" == "0" ]] && break
    if (( BENCH_INACTIVE_PARTS_WAIT_S >= max_s )); then
      BENCH_INACTIVE_PARTS_CAPPED=1
      bench_log_settle clickhouse unknown \
        "stage=inactive-parts-drain capped=true inactive_parts=$BENCH_INACTIVE_PARTS waited_s=$BENCH_INACTIVE_PARTS_WAIT_S"
      break
    fi
    if (( BENCH_INACTIVE_PARTS_WAIT_S >= next_log )); then
      bench_log_settle clickhouse unknown \
        "stage=inactive-parts-drain inactive_parts=$BENCH_INACTIVE_PARTS waited_s=$BENCH_INACTIVE_PARTS_WAIT_S"
      next_log=$(( BENCH_INACTIVE_PARTS_WAIT_S + 60 ))
    fi
    sleep 5
  done
}
