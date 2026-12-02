# pg_lamina

[pg_lamina](https://github.com/justusepostgres/pg_lamina) is a PostgreSQL 17 extension written in Rust that stores PostgreSQL heap tables as transactional Parquet segments (`lamina.segments`) and executes vectorized analytical queries via Apache DataFusion.

- **License**: [MIT](https://github.com/justusepostgres/pg_lamina/blob/main/LICENSE)
- **Repository & Documentation**: https://github.com/justusepostgres/pg_lamina
- **Release (`v0.2.0`)**: https://github.com/justusepostgres/pg_lamina/releases/tag/v0.2.0

## Configuration & Compliance

- Vanilla `pg_lamina` (`v0.2.0` Ubuntu 24.04 PG17 release) with all result-like caches kept disabled (`src/lib.rs` defaults) and `lamina.memory_limit_mb = 2048` (required for high-cardinality 100M-row aggregations; `shared_buffers` capped at 2 GB to preserve headroom under 10 concurrent sessions on 32 GiB RAM).
- Loads the single official `hits.tsv` dataset into an ordinary logged PostgreSQL heap table (`create.sql`) via `COPY ... WITH FREEZE`, then converts it using vanilla `lamina.convert_table('hits', 'hits')` without derived columns or pre-summaries.
- Executes all 43 queries via `SELECT * FROM lamina.query($$...$$);` returning full client results over `psql`, with true cold starts (`stop`, OS page cache drop, `start`) before Run 1 of each query.

## Reproduction

```bash
cd pg_lamina
./benchmark.sh
```
