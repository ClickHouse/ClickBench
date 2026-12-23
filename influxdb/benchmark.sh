#!/bin/bash
export BENCH_DOWNLOAD_SCRIPT="download-hits-tsv"
# InfluxDB cannot spill to disk, so some queries may never finish.
export BENCH_QUERY_TIMEOUT=600
exec ../lib/benchmark-common.sh
