#!/usr/bin/env bash
# End-to-end orchestrator (one system at a time):
#   write manifest (stream mode) -> shared time-shift -> for each system:
#     start → stream-load → query → tear down → next
#   then compare / leaderboard with no backends up.
#
# Env knobs:
#   BENCH_SYSTEMS        comma/space list (default: prometheus,clickhouse,
#                        mimir,cortex,victoriametrics-single,
#                        victoriametrics-cluster,elasticsearch,thanos,thanos-query-frontend)
#   BENCH_SCALE          size profile name or int (default L = 64)
#   BENCH_SIZE           size name for results paths (default: derived from BENCH_SCALE)
#   BENCH_DAYS           window length in days (default 30)
#   BENCH_STEP           sample step seconds (default: from size profile; L=15, XL=10)
#   BENCH_GEN_WORKERS    parallel frame-generation workers (default: half host CPUs)
#   BENCH_LOAD_CONNECTIONS  parallel load connections (default: per-adapter;
#                        prometheus=quarter cores, mimir=quarter cores,
#                        cortex=quarter cores, victoriametrics-single/cluster=all cores,
#                        clickhouse=all cores,
#                        elasticsearch=half cores)
#   BENCH_REGEN          1 to force manifest regeneration
#   BENCH_WRITE_FRAMES   1 to also materialize PB (small windows only)
#   BENCH_TIME_SHIFT_S   override the computed shift (e.g. 0 to disable)
#   BENCH_SHIFT_MARGIN_S seconds before "now" to land the window end (default 300)
#   BENCH_MACHINE        machine label (default: hostname)
#   BENCH_EPS / BENCH_EPS_REL / BENCH_STRICT
#   Cluster knobs: BENCH_NODES, BENCH_NAMESPACES, BENCH_PODS_PER_NS,
#     BENCH_CONTAINERS_PER_POD, BENCH_CPUS_PER_NODE, BENCH_WORKLOADS_PER_NS
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
# shellcheck source=lib/bench_common.sh
source "$ROOT/lib/bench_common.sh"
# Under time travel the clock is in 2024 only while an adapter runs (see
# lib/bench_clock.sh); never leave it there, whichever way run.sh exits.
trap 'bench_clock_real || true' EXIT

DATASET_DIR="$ROOT/dataset"
# Resolve the size name and scale before anything else uses BENCH_SIZE_PATH.
# Default to L only when neither BENCH_SCALE nor BENCH_SIZE was given, so an
# explicit BENCH_SIZE does not collide with a defaulted BENCH_SCALE.
if [[ -z "${BENCH_SCALE:-}" && -z "${BENCH_SIZE:-}" ]]; then
  BENCH_SCALE="L"
fi
_SCALE_RESOLVED="$(bench_resolve_scale)"
SCALE_SIZE="$(printf '%s' "$_SCALE_RESOLVED" | cut -f1)"
SCALE="$(printf '%s' "$_SCALE_RESOLVED" | cut -f2)"
SIZE_PATH="$(printf '%s' "$_SCALE_RESOLVED" | cut -f3)"
export BENCH_SCALE="$SCALE"
export BENCH_SIZE="${SCALE_SIZE:-$SIZE_PATH}"
export BENCH_SIZE_PATH="$SIZE_PATH"
DAYS="${BENCH_DAYS:-30}"
if [[ -n "${BENCH_STEP:-}" ]]; then
  STEP="$BENCH_STEP"
else
  STEP="$(python3 "$ROOT/lib/scale_size.py" step --scale "$SCALE")"
fi
export BENCH_STEP="$STEP"
MARGIN="${BENCH_SHIFT_MARGIN_S:-300}"
MACHINE="${BENCH_MACHINE:-$(hostname -s 2>/dev/null || echo local)}"
EPS="${BENCH_EPS:-1e-6}"
EPS_REL="${BENCH_EPS_REL:-1e-9}"
# Every system is a native process with the whole machine and its own server
# defaults (no caps, no thread tuning).

echo "== resources: whole machine per system (host=$(nproc) cpus), gen_workers=$BENCH_GEN_WORKERS, load_connections=${BENCH_LOAD_CONNECTIONS:-per-adapter} ==" >&2
echo "== size profile: ${SCALE_SIZE:-custom} (scale=$SCALE step=$STEP) path=$SIZE_PATH ==" >&2

need_regen=0
if [[ ! -f "$DATASET_DIR/manifest.json" || "${BENCH_REGEN:-0}" == "1" ]]; then
  need_regen=1
else
  # Regenerate when effective knobs differ from the on-disk manifest.
  want_days="$(python3 -c "print(round((round(float('$DAYS')*86400/float('$STEP'))-1)*float('$STEP')/86400,4) if float('$DAYS')>0 else 0)")"
  cur_scale="$(python3 -c "import json;print(json.load(open('$DATASET_DIR/manifest.json')).get('scale'))")"
  cur_size="$(python3 -c "import json;print(json.load(open('$DATASET_DIR/manifest.json')).get('scale_size'))")"
  cur_step="$(python3 -c "import json;print(json.load(open('$DATASET_DIR/manifest.json')).get('step_seconds'))")"
  cur_days="$(python3 -c "import json;print(json.load(open('$DATASET_DIR/manifest.json')).get('days'))")"
  if [[ "$cur_scale" != "$SCALE" || "$cur_size" != "$SCALE_SIZE" || "$cur_step" != "$STEP" || "$cur_days" != "$want_days" ]]; then
    need_regen=1
  fi
fi

if [[ "$need_regen" == "1" ]]; then
  GEN_ARGS=(--scale "${SCALE_SIZE:-$SCALE}" --out-dir "$DATASET_DIR")
  [[ -n "${BENCH_NODES:-}" ]]              && GEN_ARGS+=(--nodes "$BENCH_NODES")
  [[ -n "${BENCH_NAMESPACES:-}" ]]         && GEN_ARGS+=(--namespaces "$BENCH_NAMESPACES")
  [[ -n "${BENCH_PODS_PER_NS:-}" ]]        && GEN_ARGS+=(--pods-per-ns "$BENCH_PODS_PER_NS")
  [[ -n "${BENCH_CONTAINERS_PER_POD:-}" ]] && GEN_ARGS+=(--containers-per-pod "$BENCH_CONTAINERS_PER_POD")
  [[ -n "${BENCH_CPUS_PER_NODE:-}" ]]      && GEN_ARGS+=(--cpus-per-node "$BENCH_CPUS_PER_NODE")
  [[ -n "${BENCH_WORKLOADS_PER_NS:-}" ]]   && GEN_ARGS+=(--workloads-per-ns "$BENCH_WORKLOADS_PER_NS")
  GEN_ARGS+=(--step "$STEP")
  [[ "$DAYS" != "0" && "$DAYS" != "0.0" ]] && GEN_ARGS+=(--days "$DAYS")
  if [[ "${BENCH_WRITE_FRAMES:-0}" == "1" ]]; then
    GEN_ARGS+=(--write-frames)
  fi
  echo "== generating manifest (size=${SCALE_SIZE:-custom} scale=$SCALE days=$DAYS step=$STEP) ==" >&2
  python3 "$ROOT/generate.py" "${GEN_ARGS[@]}"
fi

END_UNIX="$(python3 -c "import json;print(json.load(open('$DATASET_DIR/manifest.json'))['end_unix'])")"
TOTAL_SAMPLES="$(python3 -c "import json;print(json.load(open('$DATASET_DIR/manifest.json'))['total_samples'])")"
echo "== dataset: samples=$TOTAL_SAMPLES end_unix=$END_UNIX ==" >&2

# 2) Compute the single shared load-time shift.
if [[ -n "${BENCH_TIME_SHIFT_S:-}" ]]; then
  SHIFT_S="$BENCH_TIME_SHIFT_S"
else
  NOW="$(date +%s)"
  SHIFT_S=$(( NOW - MARGIN - END_UNIX ))
fi
echo "== time shift: ${SHIFT_S}s (window end -> now-${MARGIN}s) ==" >&2

# BENCH_RESULTS_DIR is NOT exported: adapters default to their dated
# per-system directory (<system>/results/$BENCH_RUN_DATE); a user-set
# override still passes through the environment.
export BENCH_DATASET_DIR="$DATASET_DIR"
export BENCH_TIME_SHIFT_S="$SHIFT_S"
export BENCH_MACHINE="$MACHINE"
export BENCH_GEN_WORKERS BENCH_LOAD_CONNECTIONS

check_query_errors() {
  local f="$1" backend="$2"
  BENCH_STRICT="${BENCH_STRICT:-0}" python3 - "$f" "$backend" <<'PY'
import json, os, sys
f, backend = sys.argv[1], sys.argv[2]
res = json.load(open(f))
qs = res["queries"]
errs = [(q["name"], q["error"]) for q in qs if q.get("error")]
ok = len(qs) - len(errs)
if errs:
    strict = os.environ.get("BENCH_STRICT", "0") == "1"
    label = "query error(s)" if not strict else "query error(s) [STRICT]"
    print(f"[{backend}] {ok}/{len(qs)} ok, {len(errs)} {label}:", file=sys.stderr)
    for name, e in errs:
        print(f"  - {name}: {e}", file=sys.stderr)
    if strict:
        sys.exit(1)
else:
    print(f"[{backend}] all {len(qs)} queries executed without error", file=sys.stderr)
PY
}

# 3) One system at a time; never background multiple adapters.
SYSTEMS="$(bench_parse_systems)"
echo "== systems (one at a time): $SYSTEMS ==" >&2
for sys in $SYSTEMS; do
  script="$ROOT/$sys/benchmark.sh"
  if [[ ! -x "$script" && ! -f "$script" ]]; then
    echo "ERROR: unknown system '$sys' (missing $script)" >&2
    exit 2
  fi
  echo "== [$sys] start (peers must be down) ==" >&2
  bench_assert_no_peers
  # Every system starts at the same travel instant, whatever ran before it.
  bench_clock_travel
  bash "$script"
  bench_clock_real
  # A BENCH_ONLY_QUERIES run writes its subset elsewhere and leaves the
  # recorded result alone, so there is nothing to check or compare here.
  if [[ -z "${BENCH_ONLY_QUERIES:-}" ]]; then
    check_query_errors "$(bench_results_dir "$sys")/$MACHINE.json" "$sys"
  fi
  echo "== [$sys] done; torn down ==" >&2
done

if [[ -n "${BENCH_ONLY_QUERIES:-}" ]]; then
  echo "== subset run (BENCH_ONLY_QUERIES); skipping comparison ==" >&2
  exit 0
fi

echo "== done; per-adapter JSON is under <adapter>/results/${SIZE_PATH}/${BENCH_RUN_DATE}/ ==" >&2
