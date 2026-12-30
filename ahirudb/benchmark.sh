#!/bin/bash
export BENCH_DOWNLOAD_SCRIPT=download-hits-parquet-single
export BENCH_RESTARTABLE=no
export BENCH_CONCURRENT_DURATION=0
export BENCH_QUERY_TIMEOUT="${BENCH_QUERY_TIMEOUT:-600}"
export BENCH_STARTUP_QUERY="SELECT 1 FROM hits LIMIT 1"
exec ../lib/benchmark-common.sh
