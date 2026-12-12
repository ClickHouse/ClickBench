#!/bin/bash
export BENCH_DOWNLOAD_SCRIPT="download-hits-csv"
export BENCH_RESTARTABLE=no
# Turso has queries it simply cannot finish: Q5 (COUNT(DISTINCT UserID))
# ran for ~7h on c6a.4xlarge on 2026-07-21 and was still going when the
# global timeout killed the run at query 5 of 43, throwing away the four
# results it did have. 600s is ~1.7x the slowest query that has actually
# completed here (Q3, 353s cold), so it doesn't cut off anything turso can
# really do, and it bounds the hopeless ones at 600s each instead of
# unbounded. See timeout-seconds for the matching global budget.
export BENCH_QUERY_TIMEOUT="${BENCH_QUERY_TIMEOUT:-600}"
exec ../lib/benchmark-common.sh
