#!/bin/bash
export BENCH_DOWNLOAD_SCRIPT="download-hits-parquet-single"
export BENCH_RESTARTABLE=no
# Each query runs a fresh WCOL process: there is no server and no scheduler shared across
# connections, so the concurrent-QPS test would only oversubscribe the machine. Skip it by
# default, like DuckDB (Parquet); override BENCH_CONCURRENT_DURATION to re-enable. See #946.
export BENCH_CONCURRENT_DURATION="${BENCH_CONCURRENT_DURATION:-0}"
# Measure startup with a query that opens the file and answers from its footer.
export BENCH_STARTUP_QUERY="SELECT COUNT(*) FROM hits"
exec ../lib/benchmark-common.sh
