#!/bin/bash
export BENCH_DOWNLOAD_SCRIPT="download-hits-parquet-single"
export BENCH_DURABLE=yes
export BENCH_CONCURRENT_DURATION=0
export BENCH_CHECK_TIMEOUT=1800
exec ../lib/benchmark-common.sh
