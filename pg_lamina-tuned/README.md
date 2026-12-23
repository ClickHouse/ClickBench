# pg_lamina (tuned)

[pg_lamina](https://github.com/justusepostgres/pg_lamina) is a PostgreSQL 17 extension written in Rust that stores PostgreSQL heap tables as transactional Parquet segments (`lamina.segments`) and executes vectorized analytical queries via Apache DataFusion.

- **License**: [MIT](https://github.com/justusepostgres/pg_lamina/blob/main/LICENSE)
- **Repository & Documentation**: https://github.com/justusepostgres/pg_lamina
- **Release (`v0.2.0`)**: https://github.com/justusepostgres/pg_lamina/releases/tag/v0.2.0

## Tuning

This is a tuned entry (`"tuned": "yes"` in `template.json`). `install` writes these `pg_lamina` settings, which differ from the defaults of `v0.2.0`, to `clickbench.conf`:

- Ten execution features that are off by default are turned on: `lamina.fair_spill_pool`, `lamina.packed_spill_sort`, `lamina.dictionary_filter`, `lamina.encoded_counts`, `lamina.direct_statistics`, `lamina.exact_top_count`, `lamina.parent_bucket_topk`, `lamina.integer_prepass`, `lamina.late_materialization`, `lamina.timestamp_window`.
- `lamina.metadata_cache_mb = 128` (default is `32`) and `lamina.statistics_cache_mb = 64` (default is `8`).

## Configuration & Compliance

- `pg_lamina` `v0.2.0` (Ubuntu 24.04 PG17 release) with all cross-query result/filter caches kept disabled at their defaults (`condition_cache`, `condition_count_cache`, `cache_limited_scans`, `row_selection_cache`, `decoded_selection_cache`, `physical_plan_cache`, `integer_prepass_cache`).
- Hardware-scaled PostgreSQL and `pg_lamina` execution settings in `clickbench.conf`:
  - `lamina.query_workers = $(nproc)` (parallelism scaled to host vCPUs; default is `4`), `lamina.memory_limit_mb` scaled to `RAM / 8` clamped to `1024..4096` MiB (`~3840` MiB on 32 GiB RAM), and `shared_buffers` capped at 2 GB to preserve headroom during 10-connection concurrent QPS.
  - Standard PostgreSQL standalone bulk-load WAL settings (`wal_level = minimal`, `max_wal_senders = 0`, `max_wal_size = 2GB`) so `COPY ... WITH FREEZE` avoids redundant WAL bloat while preserving full commit durability.
- Loads the single official `hits.tsv` dataset into an ordinary logged PostgreSQL heap table (`create.sql`) via `COPY ... WITH FREEZE`, then converts it using `lamina.convert_table('hits', 'hits')` without derived columns or pre-summaries.
- Executes all 43 queries via `SELECT * FROM lamina.query($$...$$);` returning full client results over `psql`, with true cold starts (`stop`, OS page cache drop, `start`) before Run 1 of each query.

## Reproduction

```bash
cd pg_lamina-tuned
./benchmark.sh
```
