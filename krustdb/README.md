# KrustDB

This entry runs the native SQL reader for immutable column archives. [KrustDB](https://github.com/marginalzero/KrustDB/tree/4f293f108f229d0ab09ea9c5d0f665cee1f17d37) is built from the pinned source with Cargo's locked dependencies and the SQL feature. The installer checks the source and Rust installer checksums. The same revision supplies the Parquet importer.

Use a fresh Ubuntu 24.04 x86-64 or ARM64 benchmark VM with root or passwordless sudo. Run `./benchmark.sh` here from the ClickBench tree. The [shared driver](../lib/benchmark-common.sh) installs the dependencies, downloads the single Parquet file, measures loading and starts the queries. It drops machine caches between query groups. Use a disposable VM.

## What runs

- [schema.json](schema.json) fixes the 105 source columns in order. The importer reads one million rows per batch, preserves row order, encodes UTF-8 strings as local dictionaries and stores integer columns as compressed q vectors. The load checks the source and manifest for all 99,997,497 rows.
- [queries.sql](queries.sql) follows the [DuckDB workload](../duckdb/queries.sql). Dates use days since the Unix epoch and timestamps use UTC seconds. The translations use `minute_of_hour`, `minute_start`, `OCTET_LENGTH` and `url_host` for minute extraction, minute truncation, byte length and host extraction. Filtering, grouping, sorting and aggregation run inside KrustDB.
- A small Unix socket wrapper connects each client to one shared `krustdb --column-store hits` process. Readiness binds an empty projection. Each client measures the request from connection through receipt and output of the full JSON response. Startup is measured separately. Concurrent clients queue at this same process, which can parallelize a query internally.
- The driver restarts the server for each cold query and uses the same process for the two repeats. Only input data are cached. The archive size includes all files under `hits/`.

## Configurations

The default entry uses automatic query parallelism, a 512 MiB decoded-input cache and no optional scan index. The [indexed entry](../krustdb-tuned/) uses the same queries and source with generic indexing enabled during load and a larger input cache. The importer uses four packing workers in both entries.

## Source and licensing

[KrustDB](https://github.com/marginalzero/KrustDB/blob/4f293f108f229d0ab09ea9c5d0f665cee1f17d37/LICENSE) is licensed under AGPL-3.0-only. The [translated SQL](queries.sql) adapts the ClickHouse ClickBench DuckDB queries for KrustDB's integer dates, timestamp functions and string operations. These translations retain the [ClickBench license](../LICENSE) ([CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)).
