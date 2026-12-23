#!/usr/bin/env bash
set -euo pipefail

export BENCH_DOWNLOAD_SCRIPT="${BENCH_DOWNLOAD_SCRIPT-download-hits-tsv}"
exec ../lib/benchmark-common.sh
