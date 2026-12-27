# mini-duckdb

[mini-duckdb](https://github.com/zeroli/mini-duckdb) is a C++17 teaching engine. Run `./benchmark.sh` to build the
upstream `miniduck` shell and run the benchmark. `load` adds the column names
to the headerless CSV. Each query uses `read_csv` with header detection disabled.

Timings include startup, CSV reading and table output. The CLI can return
status zero on SQL errors, so the wrapper also requires a result table.
`BENCH_QUERY_TIMEOUT` defaults to 600 seconds.
