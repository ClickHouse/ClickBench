# quackless

[quackless](https://github.com/omerfaizan10/quackless) is an in-memory Rust engine. Run `./benchmark.sh` on a large-memory
machine. The CLI holds the entire CSV in memory while building all 105 columns.
The usual 32 GiB instance cannot hold even the input bytes.

`load` adds a header to the Hits CSV. The CLI finds `schema.sql` one level
above its data directory. Each timing includes startup, loading the CSV,
executing the query and printing the result. `BENCH_QUERY_TIMEOUT` defaults
to 600 seconds.
