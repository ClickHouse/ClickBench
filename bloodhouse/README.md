# BloodHouse

[BloodHouse](https://github.com/sdairs/bloodhouse) is an experimental port
of ClickHouse to [Blood](https://github.com/anomalyco/blood). Run
`./benchmark.sh` from this directory on Ubuntu 24.04 (x86-64 or ARM64).
The installer builds `bloodhouse-server` from a pinned revision using
Blood 0.0.25 and the upstream release flags.

The server listens on `127.0.0.1:18123`. It uses the ClickHouse schema
and loads the same 100 Parquet files in one `INSERT INTO hits FROM INFILE`.
BloodHouse writes its own MergeTree parts. The load checks for 99,997,497
rows, and `system.tables.total_bytes` reports the size of the active parts.

All 43 ClickHouse queries run unchanged. `curl` measures the full HTTP
round trip, including the TabSeparated response. The shared driver restarts
the server for cold runs and runs the concurrent throughput test.

The pinned revision has no license file, so the entry uses
`"proprietary": "yes"` for ClickBench's open source filter.
