#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
test ! -e hits.tsv && test ! -e hits.tsv.gz
curl --fail --location --retry 5 --retry-all-errors --output hits.tsv.gz https://datasets.clickhouse.com/hits_compatible/hits.tsv.gz
gzip -dc hits.tsv.gz > hits.tsv
rows=$(wc -l < hits.tsv)
[[ "$rows" == 99997497 ]] || { echo "Unexpected source row count: $rows" >&2; exit 1; }
echo "Source rows: $rows"
