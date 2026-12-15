#!/usr/bin/env bash
# Cross-language bit-identity gate for the Go loader (loadgen/).
#
# Generates remote-write frames from the Python reference generator
# (lib/stream_gen.py) and from the Go loader for the same manifests, decodes
# both to a canonical stream (sorted labels, timestamp_ms, float64 bit
# pattern), and requires identical sha256 hashes.
#
# Case A: the default 240-step dataset, all 8 frames, no time shift.
# Case B: the 30d scale=1 window (172800 steps, 5760 frames), sampled frames
#         first/middle/last, with a nonzero time shift.
set -euo pipefail

TDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$TDIR/.." && pwd)"

BIN="$ROOT/loadgen/loadgen"
if [[ ! -x "$BIN" ]]; then
  echo "[identity] building Go loader" >&2
  (cd "$ROOT/loadgen" && go build -o loadgen .)
fi

WORK="$(mktemp -d /tmp/loadgen-identity.XXXXXX)"
cleanup() { rm -rf "$WORK"; }
trap cleanup EXIT

fail=0

check_case() {
  local name="$1" dataset="$2" frames="$3" shift_ms="$4"
  local py_frames="$WORK/$name.py.frames"
  local go_frames="$WORK/$name.go.frames"

  local frames_arg=()
  [[ -n "$frames" ]] && frames_arg=(--frames "$frames")

  python3 "$TDIR/gen_frames_python.py" \
    --dataset-dir "$dataset" --out "$py_frames" \
    --time-shift-ms "$shift_ms" "${frames_arg[@]}"
  "$BIN" \
    --dataset-dir "$dataset" --frames-out "$go_frames" \
    --time-shift-ms "$shift_ms" ${frames:+--frames "$frames"}

  local py_hash go_hash
  py_hash="$(python3 "$TDIR/frames_hash.py" "$py_frames")"
  go_hash="$(python3 "$TDIR/frames_hash.py" "$go_frames")"
  echo "[identity] $name python: $py_hash"
  echo "[identity] $name go:     $go_hash"
  if [[ "$py_hash" != "$go_hash" ]]; then
    echo "[identity] FAIL: $name canonical hashes differ" >&2
    fail=1
  else
    echo "[identity] OK: $name"
  fi
}

echo "[identity] case A: default 240-step dataset (all frames, shift=0)" >&2
mkdir -p "$WORK/ds_default"
python3 "$ROOT/generate.py" --out-dir "$WORK/ds_default" >/dev/null 2>&1
check_case "default" "$WORK/ds_default" "" 0

echo "[identity] case B: 30d scale=1 window (frames 0,2880,5759, shift=123000ms)" >&2
mkdir -p "$WORK/ds_30d"
python3 "$ROOT/generate.py" --out-dir "$WORK/ds_30d" --days 30 --scale 1 >/dev/null 2>&1
check_case "30d-sampled" "$WORK/ds_30d" "0,2880,5759" 123000

if [[ "$fail" != "0" ]]; then
  echo "[identity] RESULT: FAIL" >&2
  exit 1
fi
echo "[identity] RESULT: PASS (Go and Python generators are bit-identical)"
