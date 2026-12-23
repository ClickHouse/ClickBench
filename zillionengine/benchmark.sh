#!/bin/bash
export BENCH_DOWNLOAD_SCRIPT="download-hits-parquet-single"
export BENCH_RESTARTABLE=no
# Single-process engine: each query starts a fresh process, so the concurrent-QPS test only oversubscribes RAM.
# Skipped by default as other single-process entries do (issue #946; PR #943); override BENCH_CONCURRENT_DURATION to run it. The QPS is supplementary, not in the reports (#946).
export BENCH_CONCURRENT_DURATION="${BENCH_CONCURRENT_DURATION:-0}"
exec ../lib/benchmark-common.sh
