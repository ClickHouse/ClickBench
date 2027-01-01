#!/usr/bin/env bash
# Run on a disposable Ubuntu VM. The shared driver drops machine caches.
set -euo pipefail
cd "$(dirname "$0")"
umask 077
export TZ=UTC PYTHONDONTWRITEBYTECODE=1
export BENCH_DOWNLOAD_SCRIPT=download-hits-parquet-single
export BENCH_QUERIES_FILE=queries.sql BENCH_RESTARTABLE=yes BENCH_DURABLE=yes
export BENCH_TRIES=3 BENCH_STARTUP_TRIES=3
# Match the socket client's 300-second read timeout in bridge.rs.
export BENCH_QUERY_TIMEOUT="${BENCH_QUERY_TIMEOUT:-300}"
# One shared archive process serves the driver's concurrent clients.
exec ../lib/benchmark-common.sh
