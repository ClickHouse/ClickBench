#!/bin/bash
export BENCH_DOWNLOAD_SCRIPT="download-hits-parquet-partitioned"
# Embedded engine: no daemon to restart, the data is in the storage.
export BENCH_RESTARTABLE=no
exec ../lib/benchmark-common.sh
