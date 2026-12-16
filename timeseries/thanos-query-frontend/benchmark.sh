#!/usr/bin/env bash
# Thanos with query-frontend range splitting (separate leaderboard entry).
#
# Same binaries, same sidecar topology, same dataset, and same settle as the
# `thanos` entry; the only difference is that `thanos query-frontend` sits in
# front of `thanos query` and cuts each range query into sequential
# --query-range.split-interval chunks. The whole adapter lives in
# thanos/benchmark.sh; this wrapper only selects the entry.
#
# Why a separate entry instead of a flag on the `thanos` entry: splitting
# changes the query execution shape (one benchmark query becomes N sequential
# sub-queries), so it is not a tuning constant and it is not something every
# other system in the suite does. Keeping both entries lets the board show the
# stock topology's result, including the queries it cannot answer within the
# host's memory budget, next to the cost of the mitigation. See README.md.
#
# Env: every BENCH_THANOS_* knob from thanos/benchmark.sh applies. The two that
# define this entry are set here and should not be overridden:
#   BENCH_THANOS_SYSTEM=thanos-query-frontend
#   BENCH_THANOS_FRONTEND=1
set -euo pipefail

PDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$PDIR/.." && pwd)"

export BENCH_THANOS_SYSTEM="thanos-query-frontend"
export BENCH_THANOS_FRONTEND=1

exec bash "$ROOT/thanos/benchmark.sh"
