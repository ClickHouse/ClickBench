# KrustDB

This entry runs the native SQL reader for immutable column archives. [KrustDB 0.1.1](https://github.com/marginalzero/KrustDB/tree/8d7df8ffd272809da3f660ad371c9394a9828a6e) is built from the pinned source with Cargo's locked dependencies and the SQL feature. The installer checks the source and Rust installer checksums. The same revision supplies the Parquet importer.

Use a fresh Ubuntu 24.04 x86-64 or ARM64 benchmark VM with root or passwordless sudo. Run `./benchmark.sh` here from the ClickBench tree. The [shared driver](../lib/benchmark-common.sh) installs the dependencies, downloads the single Parquet file, measures loading and starts the queries. It drops machine caches between query groups. Use a disposable VM.

## What runs

The [archive reader](https://github.com/marginalzero/KrustDB/blob/8d7df8ffd272809da3f660ad371c9394a9828a6e/engine/src/sql/archive/plan.rs) supports a subset of single-table SQL. It combines predicates with `AND`, supports `LIKE '%literal%'` for substring searches and restricts `HAVING` to comparisons on counts. It rejects `OR` and prefix patterns such as `LIKE 'x%'`.

- [schema.json](schema.json) fixes the 105 source columns in order. The importer reads one million rows per batch, preserves row order, encodes UTF-8 strings as local dictionaries and stores integer columns as compressed q vectors. The load checks the source and manifest for all 99,997,497 rows.
- [queries.sql](queries.sql) follows the [DuckDB workload](../duckdb/queries.sql). Dates use days since the Unix epoch and timestamps use UTC seconds. The translations use `minute_of_hour`, `minute_start`, `OCTET_LENGTH` and `url_host` for minute extraction, minute truncation, byte length and host extraction. Filtering, grouping, sorting and aggregation run inside KrustDB.
- A small Unix socket wrapper connects each client to one shared `krustdb --column-store hits` process. Readiness binds an empty projection. Each client measures the request from connection through receipt and output of the full JSON response. Startup is measured separately. Concurrent clients queue at this same process, which can parallelize a query internally.
- The driver restarts the server for each cold query and uses the same process for the two repeats. Only input data are cached. The archive size includes all files under `hits/`.

## Automatic column statistics

During the timed load, both entries record the minimum, maximum and exact signed 128-bit sum for each integer column in each partition. The reader can combine those statistics when all rows in a partition qualify. Partial selections still read the values. The statistics file counts toward storage.

The default reader can retain equality codes, runs of repeated values and a partition membership filter for a wide integer column within its input cache. For substring searches it can retain dictionary blocks containing a three-byte sequence, including neighboring spellings. It checks the complete predicate against the original values on each request. Neither entry caches query results.

The default reader counts distinct values on every execution, including when it reuses per-row equality codes from an earlier query. Only the indexed entry can use a full-column cardinality certified during the timed load.

## Configurations

The default entry uses automatic query parallelism, a 512 MiB decoded-input cache and no optional scan index. The [indexed entry](../krustdb-tuned/) uses the same queries and source with generic indexing enabled during load and a larger input cache. The importer uses four packing workers in both entries.

## Source and licensing

[KrustDB](https://github.com/marginalzero/KrustDB/blob/8d7df8ffd272809da3f660ad371c9394a9828a6e/LICENSE) is licensed under AGPL-3.0-only. The [translated SQL](queries.sql) adapts the ClickHouse ClickBench DuckDB queries for KrustDB's integer dates, timestamp functions and string operations. These translations retain the [ClickBench license](../LICENSE) ([CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)).
