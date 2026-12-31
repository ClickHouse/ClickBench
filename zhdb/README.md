# zhdb

[zhdb](https://github.com/donge/zhdb) is a single-node SQL database
written in Zig. This entry uses its persistent columnar storage and
PostgreSQL wire protocol. The category is Enthusiast.

## Reproduce

On a fresh Ubuntu 24.04 ARM64 or x86-64 VM with sudo access, run
`./benchmark.sh` from the zhdb directory of a ClickBench checkout.
The shared driver installs the system, downloads the Athena Parquet file,
loads it, measures startup, runs each query three times with a cold
restart before the first run, and measures concurrent throughput.

The installer builds [zhdb at 3686028](https://github.com/donge/zhdb/tree/36860285d7e36c970aed99b62e63cb90a289e87c)
and [zhdb-support at e8a6dfc](https://github.com/donge/zhdb-support/tree/e8a6dfcc9ddfc75668c6b5d623ab46a27d3ef47e)
with Zig 0.17.0 ReleaseFast. PyArrow 21.0.0 is used only during import.
The 2026-12-31 run used Ubuntu 24.04 ARM64 on one c8g.4xlarge Spot instance
in cn-north-1 with a 100 GiB gp3 volume. The source and support trees,
compiler, Python wheels and official Athena Parquet file were staged
locally. The two source trees were checked against the commits above.
The Parquet file was verified against its 14,779,976,446-byte size and
multipart ETag before the run. A separate link was kept for validation.
The shared [driver](https://github.com/ClickHouse/ClickBench/blob/dcb907ca66c587319668b87f80c495728c4b851e/lib/benchmark-common.sh)
used its default concurrency settings (10 clients, 600 seconds).

## Storage and execution

The importer uses the Parquet schema, converts EventDate from epoch days
to ISO date text and writes all 105 columns to hits.zdb. The SQL schema
documents the table. The TSV schema is used only by the optional TSV
import path. Load includes automatic dictionary encoding, Zstandard
compression and sync. Queries read the durable snapshot without Parquet.

Each query launches pgquery, a libpq client that opens a fresh local
connection, sends the SQL, receives the result and prints every row.
Bash 5 measures wall time from process launch through exit. The readiness
probe uses the same client. The server caches decoded source columns and
blocks within a shared 5 GiB budget. Query result caching is disabled.
The block cache may hold source page summaries and dictionary mappings.
The server can reuse a reset scratch allocator across connections.
Aggregates are computed during each execution. The fallback columnar
engine is created and disposed per statement, so its local sums and
group state do not persist across queries.

For independent checks, retain a separate copy of hits.parquet before
loading. The loader removes its input on success. From a checkout of
the pinned zhdb source, run the following with DuckDB 2.0.1 installed
and the zhdb executable, snapshot, Parquet file and queries.sql in the
working directory.

```sh
ZHDB_TABLE=hits ZHDB_CLICKBENCH_COMPLIANT=1 ZHDB_RESULT_CACHE=0 ZHDB_DUMP_ALL=1 ./zhdb bench --db=hits.zdb queries.sql 2>rows.log
python3 /path/to/zhdb/bench/duck_compare.py hits.parquet rows.log --duckdb-regex
```
