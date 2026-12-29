# quackless

[quackless](https://github.com/omerfaizan10/quackless) is an in-memory Rust
engine. Run `./benchmark.sh` to build the CLI and run the benchmark.
The CLI holds the entire CSV in memory while building all 105 columns.

`load` adds a header to the Hits CSV. The CLI finds `schema.sql` one level
above its data directory. Each timing includes startup, loading the CSV,
executing the query and printing the result. `BENCH_QUERY_TIMEOUT` defaults
to 600 seconds.

## Why there are no results

On [c6a.4xlarge](https://github.com/ClickHouse/ClickBench/pull/4512#issuecomment-8109650630)
(32 GiB of RAM), the CLI ran out of memory loading the 81 GB Hits CSV.
On [m8g.metal-48xl](https://github.com/ClickHouse/ClickBench/pull/4512#issuecomment-8124056338)
(768 GiB of RAM), all 43 queries exceeded the 600-second limit, including
Q1 (`COUNT(*)`). Each query starts a new process that reloads the entire
CSV within that limit. Neither run produced a single query timing.
