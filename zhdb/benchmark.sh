#!/bin/bash
# ClickBench driver for zhdb.
#
# The shared driver (../lib/benchmark-common.sh) installs the system, downloads
# the official dataset, runs ./load once, then executes every query three times
# with a stop/drop_caches/start cold cycle before the first try.
export BENCH_DOWNLOAD_SCRIPT="${BENCH_DOWNLOAD_SCRIPT-download-hits-tsv}"
# zhdb keeps a durable snapshot and serves the PostgreSQL protocol on localhost.
export BENCH_RESTARTABLE=yes
export BENCH_DURABLE=yes
# Opening the 100M snapshot takes tens of seconds on a cold page cache.
export BENCH_CHECK_TIMEOUT="${BENCH_CHECK_TIMEOUT:-1800}"
# Never let one pathological query consume the whole machine budget. A capped
# query is recorded as null by the driver, which is the documented behaviour
# for queries a system cannot finish.
export BENCH_QUERY_TIMEOUT="${BENCH_QUERY_TIMEOUT:-1800}"
# Single-process durable server: skip the optional concurrent-QPS phase.
export BENCH_CONCURRENT_DURATION="${BENCH_CONCURRENT_DURATION:-0}"
# 105-column load: row parts + per-column assembly, then project the 25
# columns referenced by the 43 queries. These are the defaults the submitted
# c8g.4xlarge result was measured with.
export ZHDB_STREAM_COPY="${ZHDB_STREAM_COPY:-1}"
export ZHDB_STREAM_ROWS="${ZHDB_STREAM_ROWS:-500000}"
export ZHDB_STREAM_JOBS="${ZHDB_STREAM_JOBS:-2}"
export ZHDB_NO_BLKCOMP="${ZHDB_NO_BLKCOMP:-1}"
export ZHDB_NO_DICTCOMP="${ZHDB_NO_DICTCOMP:-1}"
export ZHDB_PROJECT="${ZHDB_PROJECT:-$(cat "$(dirname "$0")/projected-columns.txt")}"
exec ../lib/benchmark-common.sh
