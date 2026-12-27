# rudb

[rudb](https://github.com/tamnd/rudb) reads the single Hits Parquet file directly. Run `./benchmark.sh`
to build the pinned Rust shell and run all 43 queries. Each timed query starts
a fresh process and includes opening the file and writing the results.
The SQL uses epoch days for `EventDate` and epoch seconds for `EventTime`.
`BENCH_QUERY_TIMEOUT` defaults to 600 seconds.

By default, rudb builds a persistent native mirror of large Parquet files.
`query` sets `RUDB_PARQUET_MIRROR=0` so every query reads the original file
and `data-size` accounts for all the data used by the benchmark.
