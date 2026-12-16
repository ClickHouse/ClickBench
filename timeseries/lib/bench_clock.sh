#!/usr/bin/env bash
# Time travel for the timeseries benchmark (sourced by bench_common.sh and
# cloud-init.sh.in). Do not execute directly.
#
# The dataset window ends just before 2024-01-31. Several systems compare the
# samples against their own wall clock: the ClickHouse recent-samples table
# (routing and TTL), Mimir/Cortex retention and query_ingesters_within. With
# BENCH_TIME_TRAVEL=1 the machine clock is moved back to BENCH_TRAVEL_EPOCH so
# that every system stores and reads the manifest timestamps verbatim
# (BENCH_TIME_SHIFT_S=0).
#
# The clock is in 2024 only while a system runs: run.sh calls
# bench_clock_travel right before each adapter and bench_clock_real right
# after it, so every system starts at the same instant, whatever ran before
# it. Everything else (downloads, traces, result shipping) sees the real
# time, with TLS certificate checks. Inside an adapter, bench_with_real_clock
# runs a command (the release downloads) under the real time and then resumes
# the travel clock where it would have been.
#
# Both clocks are functions of /proc/uptime, which a clock step does not
# affect: real = BENCH_REAL_EPOCH_BASE + uptime, and during a system's window
# travel = BENCH_TRAVEL_EPOCH + (uptime - BENCH_TRAVEL_UPTIME0). The real time
# is put back from that arithmetic, without NTP; the caller turns time sync
# off before bench_clock_init so that nothing slews the clock meanwhile.
#
# Without BENCH_TIME_TRAVEL=1 (local runs) every function here is a no-op.

# The uptime source; tests point it at a file of their own.
BENCH_CLOCK_UPTIME_FILE="${BENCH_CLOCK_UPTIME_FILE:-/proc/uptime}"

bench_clock_uptime() {
  cut -d' ' -f1 "$BENCH_CLOCK_UPTIME_FILE"
}

bench_clock_enabled() {
  [[ "${BENCH_TIME_TRAVEL:-0}" == "1" && -n "${BENCH_TRAVEL_EPOCH:-}" && -n "${BENCH_REAL_EPOCH_BASE:-}" ]]
}

# bench_clock_init <travel-epoch>: record the real time against the uptime
# while the clock is still real, and export what the adapters need. Call it
# once, with time sync already off.
bench_clock_init() {
  local now up
  now="$(date -u +%s.%N)"
  up="$(bench_clock_uptime)"
  BENCH_REAL_EPOCH_BASE="$(awk -v n="$now" -v u="$up" 'BEGIN { printf "%.3f", n - u }')"
  BENCH_TRAVEL_EPOCH="$1"
  BENCH_TIME_TRAVEL=1
  export BENCH_REAL_EPOCH_BASE BENCH_TRAVEL_EPOCH BENCH_TIME_TRAVEL
}

bench_clock_real_now() {
  awk -v b="$BENCH_REAL_EPOCH_BASE" -v u="$(bench_clock_uptime)" 'BEGIN { printf "%.3f", b + u }'
}

# True when the clock is more than a day behind the real time.
bench_clock_travelling() {
  bench_clock_enabled || return 1
  local real
  real="$(bench_clock_real_now)"
  (( $(date -u +%s) < ${real%.*} - 86400 ))
}

# Move the clock to BENCH_TRAVEL_EPOCH and start a system's window.
bench_clock_travel() {
  bench_clock_enabled || return 0
  BENCH_TRAVEL_UPTIME0="$(bench_clock_uptime)"
  export BENCH_TRAVEL_UPTIME0
  echo "[clock] travel to @${BENCH_TRAVEL_EPOCH}" >&2
  date -u -s "@${BENCH_TRAVEL_EPOCH}" >/dev/null
}

# Put the real time back. A no-op when the clock is already real.
bench_clock_real() {
  bench_clock_travelling || return 0
  local real
  real="$(bench_clock_real_now)"
  echo "[clock] back to the real time @${real}" >&2
  date -u -s "@${real}" >/dev/null
}

# Continue the travel clock of the current window, as if it had never left.
bench_clock_resume_travel() {
  bench_clock_enabled || return 0
  local t
  t="$(awk -v e="$BENCH_TRAVEL_EPOCH" -v u="$(bench_clock_uptime)" -v u0="${BENCH_TRAVEL_UPTIME0:-0}" \
    'BEGIN { printf "%.3f", e + (u - u0) }')"
  date -u -s "@${t}" >/dev/null
}

# bench_with_real_clock <cmd...>: run a command under the real time (for TLS),
# then resume the travel clock if it was on. Only for steps before a system's
# servers start: a running server must not see the clock jump.
bench_with_real_clock() {
  if ! bench_clock_travelling; then
    "$@"
    return
  fi
  bench_clock_real
  local rc=0
  "$@" || rc=$?
  bench_clock_resume_travel
  return "$rc"
}
