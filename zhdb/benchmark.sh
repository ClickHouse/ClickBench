#!/bin/bash
# ClickBench driver for zhdb.
export BENCH_DOWNLOAD_SCRIPT="download-hits-parquet-single"
# Official ClickBench caching rule: query result and late-pipeline caches must be disabled.
export ZHDB_CLICKBENCH_COMPLIANT=1 ZHDB_RESULT_CACHE=0
# zhdb keeps a durable snapshot and serves PostgreSQL on localhost.
export BENCH_RESTARTABLE=yes
export BENCH_DURABLE=yes
export BENCH_CHECK_TIMEOUT="${BENCH_CHECK_TIMEOUT:-1800}"
exec ../lib/benchmark-common.sh
