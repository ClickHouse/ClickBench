#!/bin/bash
# Source data is gzipped NDJSON, fetched directly inside ./load.
export BENCH_DOWNLOAD_SCRIPT=""
export BENCH_STARTUP_QUERY='{"query": "*:*", "limit": 0}'
exec ../lib/benchmark-common.sh
