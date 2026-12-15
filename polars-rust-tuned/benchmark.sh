#!/usr/bin/env bash
set -euo pipefail
export BENCH_DOWNLOAD_SCRIPT="download-hits-parquet-single"
export BENCH_DURABLE=yes
export POLARS_MAX_THREADS=96
export RAYON_NUM_THREADS=96
export POLARS_VERBOSE=0
export PATH="$HOME/.cargo/bin:$PATH"
exec ../lib/benchmark-common.sh
