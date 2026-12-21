# TrajectDB (v1.12.0, untuned)

[TrajectDB](https://github.com/future-agi/trajectdb) is an open-source (Apache-2.0) Rust columnar analytical database with MergeTree-style `.ctseg` storage, learned PGM indexes, and vectorized SQL execution.

## Benchmark Setup
- **Repository / Version:** `https://github.com/future-agi/trajectdb` `v1.12.0` (`3f5767d4f29f6c91b785566c241c848f1f902f0a`), unmodified.
- **Configuration:** Untuned `trajectdb serve` with SQL query result cache explicitly disabled (`--disable-query-cache`), `--max-query-ms 300000`, and host-proportional `--max-query-memory-mb` (`50%` of RAM) / `--block-cache-mb` (`25%` of RAM).
- **Dataset:** Official ClickBench monolithic `hits.parquet` (`99,997,497` rows x `105` columns), ingested via TrajectDB's native Parquet bulk loader (`examples/clickbench_100m --load-only`) sorted by `(CounterID, EventDate, UserID, EventTime, WatchID)`.
- **Execution:** Standard 43 ClickBench queries (`queries.sql`) driven via `../lib/benchmark-common.sh` (`BENCH_RESTARTABLE=yes`) with full server stop + OS page-cache drop (`echo 3 > /proc/sys/vm/drop_caches`) + restart before Try 1 (cold), followed by Try 2 and Try 3 (hot).
- **Hardware Note:** Initial submitted result was recorded on GCP `n2d-standard-16` (16 vCPU AMD EPYC 7B13, 62 GiB RAM, 250 GB `pd-ssd`, Ubuntu 24.04) — matching the AWS `c6a.4xlarge` hardware class. `benchmark.sh` uses `../lib/benchmark-common.sh` verbatim so ClickBench CI can re-run directly on AWS EC2 (`c6a.4xlarge`, etc.).
