#!/bin/bash
# MornaDB on ClickBench as a server: morna-db runs as a daemon, loaded and
# queried through its PostgreSQL door with psql. The shared driver restarts
# it and drops the page cache before each query's first try; tries 2 and 3
# run against the running server. As a daemon it runs the driver's
# concurrent-QPS test with its defaults (10 connections, 600 s).
export BENCH_DOWNLOAD_SCRIPT="download-hits-parquet-single"
export BENCH_RESTARTABLE=yes
export BENCH_DURABLE=yes
exec ../lib/benchmark-common.sh
