# pinkdb

[pinkdb](https://github.com/openlearnia/pinkdb) is a Rust analytical database. Run `./benchmark.sh` to build the CLI
with its Parquet extension. Each timed invocation starts a fresh local process,
reads the single Parquet file and prints the results in table mode.
The queries use epoch days for `EventDate` and epoch seconds for `EventTime`.
`BENCH_QUERY_TIMEOUT` defaults to 600 seconds.
