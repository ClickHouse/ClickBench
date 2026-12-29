# mini-duckdb

[mini-duckdb](https://github.com/zeroli/mini-duckdb) is a C++17 teaching engine. Run `./benchmark.sh` to build the
upstream `miniduck` shell and run the benchmark. `load` adds the column names
to the headerless CSV. Each query uses `read_csv` with header detection disabled.

Timings include startup, CSV reading and table output. The CLI can return
status zero on SQL errors, so the wrapper also requires a result table.
`BENCH_QUERY_TIMEOUT` defaults to 600 seconds.

## Why there are no results

The shell reads the 81 GB CSV from scratch for each query. Even Q1
(`COUNT(*)`) took 340 to 485 seconds per attempt on `m8g.metal-48xl`.
Both full-scale runs reached ClickBench's 10-hour limit before the driver
could report all 43 queries.

The [c6a.4xlarge run](https://github.com/ClickHouse/ClickBench/pull/4513#issuecomment-8120183999)
reported through Q34, with timings for 16 queries. The
[m8g.metal-48xl run](https://github.com/ClickHouse/ClickBench/pull/4513#issuecomment-8127146688)
reported through Q35, with timings for 27 queries. The partial timings
are available in the logs. Neither run produced a complete result file.
