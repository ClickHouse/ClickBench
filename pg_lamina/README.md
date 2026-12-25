# pg_lamina (v0.5.0, untuned)

[pg_lamina](https://github.com/justusepostgres/pg_lamina) v0.5.0 is a pure-Rust granular columnar storage (Format v2) and vectorized SIMD query engine running natively inside PostgreSQL 17, 18, and 19 (zero external services, zero DataFusion).

## Benchmark Setup
- **Version:** `v0.5.0` (default untuned configuration: `shared_preload_libraries = 'pg_lamina'`, RAM-scaled `shared_buffers`, `max_worker_processes = 32`)
- **Dataset:** Official ClickBench `hits.parquet` (99,997,497 rows × 105 columns) ingested via `lamina.ingest_parquet()` sorted by `(CounterID, EventDate, UserID, EventTime, WatchID)`
- **Hardware:** AWS EC2 `c6a.4xlarge` (16 vCPU, 32 GiB RAM, 500 GB `gp2`, Ubuntu 24.04)
- **Execution:** Standard 43 ClickBench queries via `lamina.query(...)` over a persistent PostgreSQL connection (`Cold` after full PostgreSQL restart + `drop_caches`, followed by `Hot1` and `Hot2`).
