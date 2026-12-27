# mojo-duckdb

[mojo-duckdb](https://github.com/lee101/mojo-duckdb) provides vector kernels with Python bindings. Run
`./benchmark.sh` to build the shared library with the upstream Mojo nightly.

`queries.sql` lists the operations and column names for `run.py`. Unsupported
queries retain their SQL as comments so all 43 slots stay in order.
PyArrow supplies the Parquet columns, and Python orders and prints grouped
results. The timer includes process startup, file I/O,
conversion, computation and output.

| Queries | Operation |
| --- | --- |
| 1, 2, 3, 7 | Count, filter, sum, mean and date range |
| 5, 8, 16 | Integer grouping for distinct counts and frequency tables |
| 30 | Vector addition and 90 sums |

Other slots fail explicitly and produce `null` in ClickBench. User IDs stay
as signed 64-bit grouping keys. The floating-point aggregates cannot represent
these IDs exactly, so Q4 is excluded. Q5 and Q16 need substantial memory for
the group table. `BENCH_QUERY_TIMEOUT` defaults to 600 seconds.
