# duckdb-rust

[duckdb-rust](https://github.com/jakthom/duckdb-rust) uses the `codex/initial-rewrite` branch, pinned in `install`.
Run `./benchmark.sh` to build the CLI and scan the headerless Hits CSV.

`source.sql` supplies the 105 columns to `read_csv` without type inference.
Integers use BIGINT, and dates and times use their ISO text representation.
Each timing includes startup, CSV parsing and result output. Set
`BENCH_QUERY_TIMEOUT` to override the 600-second per-query limit.
