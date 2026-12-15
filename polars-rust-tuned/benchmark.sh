#!/usr/bin/env bash
set -euo pipefail

export BENCH_EXECUTABLE="./target/release/polars-rust-tuned"
export BENCH_DURABLE=yes
export POLARS_MAX_THREADS=96
export RAYON_NUM_THREADS=96
export POLARS_VERBOSE=0

# Ensure Cargo environment is loaded if installed via rustup
if [ -f "$HOME/.cargo/env" ]; then
    source "$HOME/.cargo/env"
fi

source ../lib/benchmark-common.sh
