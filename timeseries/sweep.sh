#!/usr/bin/env bash
# Scale / time sweep: run the full benchmark at several points along one axis and
# aggregate into a latency report.
#
# Two axes (pick one):
#
#   Cardinality (default): grows series count at a fixed 1h window.
#       BENCH_SWEEP_SCALES="1 2 4 8"   (scale multiplies pods-per-namespace)
#     -> tmp/sweep/scale-<S>/
#
#   Time / "days": grows history depth (samples-per-series) at fixed cardinality,
#   so the window spans many Prometheus 2h block ranges and the head compacts to
#   on-disk blocks -- the head->block read test.
#       BENCH_SWEEP_DAYS="1 3 7"       (window length in days)
#       BENCH_SWEEP_STEP=60            (sample step; <=150s so rate[5m] is valid)
#       BENCH_SWEEP_SCALE=1            (cluster scale held fixed across the sweep)
#     -> tmp/sweep/days-<D>/
#
# Each point runs run.sh over BENCH_SYSTEMS (one system at a time).
# After the sweep the working tree is restored to the documented default
# (1h window, scale 1).
#
# Env knobs:
#   BENCH_MACHINE / BENCH_SYSTEMS: same as run.sh
#   Do NOT pre-set BENCH_SCALE / BENCH_DAYS; the sweep sets them per iteration.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
# shellcheck source=lib/bench_common.sh
source "$ROOT/lib/bench_common.sh"

MACHINE="${BENCH_MACHINE:-$(hostname -s 2>/dev/null || echo local)}"
SWEEP_DIR="$ROOT/tmp/sweep"
SYSTEMS="$(bench_parse_systems)"

if [[ -n "${BENCH_SCALE:-}" || -n "${BENCH_DAYS:-}" ]]; then
  echo "ERROR: do not pre-set BENCH_SCALE/BENCH_DAYS; the sweep sets them per iteration." >&2
  echo "       Use BENCH_SWEEP_SCALES (cardinality axis) or BENCH_SWEEP_DAYS (time axis)." >&2
  exit 2
fi

DAYS="${BENCH_SWEEP_DAYS:-}"
if [[ -n "$DAYS" ]]; then
  AXIS="days"; POINTS="$DAYS"
  STEP="${BENCH_SWEEP_STEP:-60}"
  FIXED_SCALE="${BENCH_SWEEP_SCALE:-1}"
  echo "== time(days) sweep: days=[$POINTS] step=${STEP}s scale=$FIXED_SCALE systems=[$SYSTEMS] machine=$MACHINE ==" >&2
else
  AXIS="scale"; POINTS="${BENCH_SWEEP_SCALES:-1 2 4 8}"
  echo "== cardinality(scale) sweep: scales=[$POINTS] systems=[$SYSTEMS] machine=$MACHINE ==" >&2
fi

rm -rf "$SWEEP_DIR"
mkdir -p "$SWEEP_DIR"

for P in $POINTS; do
  if [[ "$AXIS" == "days" ]]; then
    label="days-$P"
    RUN_ENV=(BENCH_DAYS="$P" BENCH_STEP="$STEP" BENCH_SCALE="$FIXED_SCALE")
  else
    label="scale-$P"
    RUN_ENV=(BENCH_SCALE="$P")
  fi
  echo "== sweep $label (systems: $SYSTEMS) ==" >&2
  dest="$SWEEP_DIR/$label"
  mkdir -p "$dest"
  if ! env "${RUN_ENV[@]}" BENCH_MACHINE="$MACHINE" BENCH_SYSTEMS="${BENCH_SYSTEMS:-}" \
      bash "$ROOT/run.sh" > "$dest/run.log" 2>&1; then
    echo "ERROR: run.sh failed at $label; tail of $dest/run.log:" >&2
    tail -n 40 "$dest/run.log" >&2
    exit 1
  fi
  for sys in $SYSTEMS; do
    SIZE_PATH="$(env "${RUN_ENV[@]}" python3 "$ROOT/lib/scale_size.py" resolve | cut -f3)"
    src="$ROOT/$sys/results/$SIZE_PATH/$BENCH_RUN_DATE/$MACHINE.json"
    if [[ -f "$src" ]]; then
      cp "$src" "$dest/${sys}.json"
    else
      echo "WARN: missing $src after $label" >&2
    fi
  done
  cp "$ROOT/dataset/manifest.json" "$dest/manifest.json"
  read series samples days < <(python3 -c "import json;m=json.load(open('$dest/manifest.json'));print(m['series_count'],m['total_samples'],m.get('days',0))")
  echo "   $label -> series=$series samples=$samples days=$days (saved $dest)" >&2
done

echo "== aggregating sweep report ($AXIS axis) ==" >&2
python3 "$ROOT/lib/sweep_report.py" --sweep-dir "$SWEEP_DIR" --axis "$AXIS" --machine "$MACHINE" || {
  echo "WARN: sweep_report.py failed (may still be CH+Prom-shaped); per-point JSONs are in $SWEEP_DIR" >&2
}

# Restore the working tree to the documented default (1h window, scale 1).
echo "== restoring default working tree (1h window, scale 1) ==" >&2
BENCH_REGEN=1 BENCH_MACHINE="$MACHINE" BENCH_SYSTEMS="${BENCH_SYSTEMS:-prometheus,clickhouse}" \
  bash "$ROOT/run.sh" >/dev/null 2>&1 \
  || echo "WARN: default-restore run.sh failed; dataset may reflect the last sweep point" >&2
