#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
: "${UPSERTCH_LICENSE:?Set UPSERTCH_LICENSE to your 90-day / 16-vCPU developer.lic (obtain at https://rysert.com/download/)}"
test -r "$UPSERTCH_LICENSE"
export UPSERTCH_BINARY="${UPSERTCH_BINARY:-$PWD/upsertch-bin/upsertch}"
export UPSERTCH_RUN_DIR="${UPSERTCH_RUN_DIR:-$PWD/run}"
export BENCH_DOWNLOAD_SCRIPT=download-hits-tsv BENCH_RESTARTABLE=yes BENCH_DURABLE=yes
export BENCH_TRIES=3 BENCH_STARTUP_TRIES=3 BENCH_CONCURRENT_CONNECTIONS=10 BENCH_CONCURRENT_DURATION=600
exec ../lib/benchmark-common.sh
