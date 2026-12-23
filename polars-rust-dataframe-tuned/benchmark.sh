#!/usr/bin/env bash
set -euo pipefail
export BENCH_DOWNLOAD_SCRIPT="download-hits-parquet-single"
export PLAYGROUND_SKIP_RESTART_BEFORE_SNAPSHOT=yes
export BENCH_DURABLE=no
export POLARS_VERBOSE=0
export PATH="$HOME/.cargo/bin:$PATH"
exec ../lib/benchmark-common.sh
