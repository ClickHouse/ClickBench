#!/bin/bash
export BENCH_DOWNLOAD_SCRIPT=download-hits-parquet-partitioned
export BENCH_RESTARTABLE=no
export BENCH_CONCURRENT_DURATION="${BENCH_CONCURRENT_DURATION:-0}"
# SELECT 1 is unsupported. This opens the files and can skip all row groups.
export BENCH_STARTUP_QUERY="SELECT COUNT(*) FROM t WHERE EventDate IS NULL"
exec ../lib/benchmark-common.sh
