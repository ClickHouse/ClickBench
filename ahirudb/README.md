# ahirudb

[ahirudb](https://github.com/dotneet/ahirudb) runs the queries on the single
Hits Parquet file. Run `./benchmark.sh` to build the Rust adapter and start
the benchmark.

The upstream shell keeps multiple copies of an input file in memory. The
adapter uses the engine's `Session` API to request byte ranges from a local
file. The engine chooses which bytes to read, decodes Parquet, and executes
the SQL. The adapter uses the upstream shell's CSV renderer for results.

Each query starts a fresh process. Timings include startup, I/O and output.
`EventDate` and `EventTime` are epoch days and seconds, respectively.
`BENCH_QUERY_TIMEOUT` defaults to 600 seconds.
