#!/usr/bin/env bash
# All versions use the published scale factor 32 Native files.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${HERE}/../tpcds.sh"
mkdir -p "${HERE}/data"
bucket=https://clickhouse-public-datasets.s3.eu-central-1.amazonaws.com/versions-benchmark
for table in "${TPCDS_TABLES[@]}"; do
    file="tpcds_${table}.native.zst"
    wget -c -P "${HERE}/data" "${bucket}/${file}"
done
