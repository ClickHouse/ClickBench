# pg_lamina (v0.5.1, untuned)

[pg_lamina](https://github.com/justusepostgres/pg_lamina) v0.5.1 is a pure-Rust granular columnar storage (Format v2) and vectorized SIMD query engine running natively inside PostgreSQL 17, 18, and 19 (zero external services, zero DataFusion).

## Benchmark Setup
- **Version:** `v0.5.1` (`shared_preload_libraries = 'pg_lamina'`, RAM-scaled `shared_buffers`, `max_worker_processes = 32`, `lamina.dict_code_counts = off`)
- **Dataset:** Official ClickBench `hits.parquet` (99,997,497 rows × 105 columns) ingested via `lamina.ingest_parquet()` sorted by `(CounterID, EventDate, UserID, EventTime, WatchID)`
- **Execution:** Standard 43 ClickBench queries via `lamina.query(...)` using `psql` per run (`Cold` after full PostgreSQL restart + `drop_caches`, followed by `Hot1` and `Hot2`).

## What the engine stores at load
Each immutable Format v2 part stores column data in 8,192-row granules along with the following per-part metadata built during `load`:
- **Primary key index (`primary.idx`):** First sort-key tuple per 8,192-row granule for binary-search range pruning on `(CounterID, EventDate, UserID, EventTime, WatchID)`.
- **Per-granule zone maps (`.mm`, `.lmm`):** Min, max, null count, and numeric sum per 8,192-row granule, plus string byte/char length min/max/sum per granule for wide string columns (used to answer ungrouped zone-map aggregates and, in Q28, to sum string lengths directly for granules that contain a single `CounterID`).
- **Column encodings:** Plain/Zstd/LZ4, Frame-of-Reference / delta / bitpack, RLE, and sorted block-compressed dictionaries (`LDK4` for strings, `IDK1` for integers) with per-code granule spans (`[first_granule, last_granule]`) for granule pruning. Unfiltered `COUNT(DISTINCT col)` on a dictionary-encoded column (Q5, Q6) reads the dictionary cardinality without scanning rows.
- **Token index (`.tidx`):** Trigram inverted index over blocked string dictionaries for substring `LIKE '%...%'` pruning.
- **Per-dictionary-value row counts (`lamina.dict_code_counts = off`):** Disabled in this entry. No per-code row counts, `top_codes` summaries, or block count/length summaries are written at load or read at query time.
- **No cross-query result cache:** Only decompressed Format v2 storage blocks are cached in the in-memory block cache (cleared on PostgreSQL restart before every cold run).
