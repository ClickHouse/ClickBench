# sqlrs

[sqlrs](https://github.com/Fedomn/sqlrs) runs through its Rust `Database` API. Run `./benchmark.sh` to build
the small command-line adapter and prepare the CSV with a lowercase header.
Each query opens the file in a new process. Timings include startup, CSV
scanning and output. `BENCH_QUERY_TIMEOUT` defaults to 600 seconds.

The binder rejects `COUNT(*)` and the non-distinct `COUNT` accumulator
keeps only the last batch. The queries use `SUM(1.0)` for row counts.
Q2 references the non-null filtered column in that sum because projecting a
constant alone after a filter fails. Averages of non-null numeric columns use
sums and row counts. The CSV reader infers types from ten records. Unsupported expressions,
conversions and execution errors propagate to the driver.
