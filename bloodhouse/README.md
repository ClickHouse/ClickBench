# BloodHouse

[BloodHouse](https://github.com/sdairs/bloodhouse) is an experimental port
of ClickHouse to [Blood](https://github.com/anomalyco/blood). Run
`./benchmark.sh` from this directory on Ubuntu 24.04 (x86-64 or ARM64).
The installer builds `bloodhouse-server` from a pinned revision using
Blood 0.0.28 and the upstream release flags.

The server listens on `127.0.0.1:18123`. It uses the ClickHouse schema
and loads the same 100 Parquet files in one `INSERT INTO hits FROM INFILE`.
BloodHouse writes its own MergeTree parts. The load checks for 99,997,497
rows, and `system.tables.total_bytes` reports the size of the active parts.

All 43 ClickHouse queries run unchanged. `curl` measures the full HTTP
round trip, including the TabSeparated response. The shared driver restarts
the server for cold runs and runs the concurrent throughput test.

BloodHouse keeps a bounded per-part query condition cache (64 MiB default on
hosts with >2 GiB RAM, 8 MiB otherwise) storing 1-bit-per-granule match bitmaps
(bit 0 = proven empty) for deterministic `WHERE`/PREWHERE filters, individual
top-level `AND` conjuncts, and single-column `ORDER BY ... LIMIT k` (`OFFSET 0`)
TopK scans, invalidated per part/table on merges and DDL (with a monotonic
part-set epoch for TopK), benefiting repeated selective filter and TopK queries.

BloodHouse also maintains a bounded 256-shard uncompressed block cache
(disabled on `<=3 GiB` RAM, `15%` RAM on `(3 GiB, 16 GiB]` with the small tier
`<=256 KiB` only, smooth linear ramp on `(16 GiB, 30 GiB]`, `min(33% RAM,
10 GiB)` on `(30 GiB, 48 GiB]`, and `clamp(20% RAM, 10 GiB, 64 GiB)` on
`>48 GiB`). The large tier (`<=1.5 MiB`) is enabled only on `>=6 GiB` caches
(`40%`, or `65%` above `16 GiB` cache), shedding and trimming under memory
pressure or concurrent heavy queries.

For large aggregations, BloodHouse uses adaptive LZ4-compressed external
`GROUP BY` spilling with smooth memory-budget spill thresholds.

On `>48 GiB` RAM hosts, BloodHouse enables a bounded 64-shard adaptive slab
pool (`clamp(6% RAM, 4 GiB, 24 GiB)` + `clamp(2% RAM, 1 GiB, 4 GiB)` demux,
shedding under pressure; disabled on `<=48 GiB`), plus startup glibc `mallopt`
tuning and multi-NUMA `MPOL_INTERLEAVE` on `>48 GiB` / `>=64` vCPU Linux hosts.

At insert and merge time, MergeTree persists exact per-part column statistics
(`count`, `min`, `max`, and 128-bit `sum` for numeric and date/time columns) in
`.bh_part_stats/<part>.stats` beside the part directories, cleaned up on merge
GC and DDL. Unfiltered table-wide `COUNT`, `MIN`, `MAX`, `SUM`, and `AVG`
queries (including linear constant-offset `SUM`/`AVG`) read these stats under a
pinned active-part snapshot without scanning row data.

The pinned revision is licensed under the MIT License (`"proprietary": "no"`).
