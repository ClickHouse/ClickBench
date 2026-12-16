#!/bin/bash
export BENCH_DOWNLOAD_SCRIPT="download-hits-parquet-partitioned"
export BENCH_RESTARTABLE=no
# Each query runs a fresh zpq process: there is no server and no shared
# scheduler across connections, so the concurrent-QPS test would only
# oversubscribe the machine. Skip it by default, like DuckDB (Parquet);
# override BENCH_CONCURRENT_DURATION to re-enable. See issue #946.
export BENCH_CONCURRENT_DURATION="${BENCH_CONCURRENT_DURATION:-0}"
# zpq has no SELECT without FROM ("zpq query: MissingFromClause"), so the
# default startup query, SELECT 1, fails and the startup time is null.
# The equivalent here opens the data and returns one constant row.
export BENCH_STARTUP_QUERY="SELECT 1 AS x FROM 'hits_*.parquet' LIMIT 1"
exec ../lib/benchmark-common.sh
