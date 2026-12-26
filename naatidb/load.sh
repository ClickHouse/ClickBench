#!/usr/bin/env bash
set -euo pipefail

: "${NAATIDB_CONNECTION_STRING:?Set NAATIDB_CONNECTION_STRING to your NaatiDB TLS connection URI}"
HITS_FILE="${HITS_FILE:-hits.parquet}"

psql "$NAATIDB_CONNECTION_STRING" -X -v ON_ERROR_STOP=1 -q <<SQL
SET statement_timeout = '60min';
\copy hits FROM '${HITS_FILE}' WITH (FORMAT parquet)
ANALYZE hits;
SQL

got=$(psql "$NAATIDB_CONNECTION_STRING" -X -v ON_ERROR_STOP=1 -tAc "SELECT COUNT(*) FROM hits;")
[ "$got" = "99997497" ] || { echo "load: hits has $got rows, expected 99997497" >&2; exit 1; }
