# TrajectDB (v1.13.1)

[TrajectDB](https://github.com/future-agi/trajectdb) is an open-source (Apache-2.0) Rust columnar analytical database with MergeTree-style `.ctseg` storage, learned PGM indexes, and vectorized SQL execution.

## Benchmark Setup
- **Repository / Version:** `https://github.com/future-agi/trajectdb` `v1.13.1` (`a3513b09614c06b1716607c8dda29826cc904cd8`), built with `RUSTFLAGS="-C target-cpu=native"`.
- **Configuration:** `trajectdb serve` with `--copy-allowed-dir "$PWD"`, `--workers 64`, SQL query result cache explicitly disabled (`--disable-query-cache`), `--max-query-ms 300000`, host-proportional `--block-cache-mb` (`33%` of RAM on `>= 30 GiB` hosts, `25%` otherwise), `--max-query-memory-mb` (`25%` of RAM), `TRAJECTDB_CT_HEAVY_SCAN_MEMORY_MB` (`25%` of RAM), `TRAJECTDB_MAX_CONCURRENT_QUERIES=64`, and glibc allocator tuning (`MALLOC_ARENA_MAX=8`, `MALLOC_MMAP_THRESHOLD_=16777216`, `MALLOC_TRIM_THRESHOLD_=16777216`).
- **Dataset & Loading:** Official ClickBench monolithic `hits.parquet` (`99,997,497` rows x `105` columns). `load` starts `trajectdb serve`, executes `create.sql` (`CREATE TABLE hits (...) ENGINE = MergeTree ORDER BY (CounterID, EventDate, UserID, EventTime, WatchID)`) via `POST /api/v1/query`, and streams `hits.parquet` into `hits` via `COPY hits FROM './hits.parquet' FORMAT PARQUET` through `POST /api/v1/query` with WAL-backed segment commits.
- **Execution:** Standard 43 ClickBench queries (`queries.sql`) driven via `../lib/benchmark-common.sh` (`BENCH_RESTARTABLE=yes`) with full server stop + OS page-cache drop (`echo 3 > /proc/sys/vm/drop_caches`) + restart before Try 1 (cold), followed by Try 2 and Try 3 (hot).
