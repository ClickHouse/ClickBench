#!/bin/bash
# The same installation, table and data as ../clickhouse; only ./query and
# queries.sql differ: the queries are in LogsQL, the query language of
# VictoriaLogs (see ../victorialogs).
export BENCH_DOWNLOAD_SCRIPT="download-hits-parquet-partitioned"
exec ../lib/benchmark-common.sh
