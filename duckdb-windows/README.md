# DuckDB on Windows (PowerShell)

This entry runs ClickBench on **Windows** using PowerShell instead of a bash
harness. Every other entry in this repository assumes a POSIX shell
(`sudo`, `/proc/sys/vm/drop_caches`, `/tmp`, `duckdb` CLI). This entry is the
Windows equivalent, and would be the first Windows result on the leaderboard.

## Why a separate entry

ClickBench is regularly used to evaluate embedded engines on developer laptops.
DuckDB is one of them, and a large share of those laptops run Windows. The
repository currently has no path for that audience, because the shared harness
in `lib/benchmark-common.sh` cannot run there.

This entry provides a self-contained PowerShell harness that reproduces the
same measurement protocol on Windows.

## Requirements

- Windows 10/11 or Windows Server 2019+
- Python 3.10+ with `duckdb` (`pip install duckdb`)
- 64 GB RAM recommended (32 GB works with `-MemoryLimit 24GB`)
- ~120 GB free disk (13.8 GB source parquet + ~20 GB database)

## File naming

The per-task scripts carry a `.ps1` extension because Windows has no shebang
mechanism. `benchmark.sh` is a POSIX shim that forwards to `benchmark.ps1` and
re-emits the harness contract (`Load time:`, `Data size:`, 43 lines of
`[cold, hot, hot],`), so the entry can also be driven from Git Bash or WSL.

## Usage

Step 1, fetch the dataset (single parquet, 13.8 GB):

    install.ps1 -DataDir D:\clickbench\data

Step 2, build the database:

    load.ps1 -DataDir D:\clickbench\data -Db D:\clickbench\hits.db

Step 3, sanity check (engine reachable, 43 statements, db readable):

    check.ps1 -Db D:\clickbench\hits.db

Step 4, run all 43 queries, 3 runs each, emit the result JSON:

    benchmark.ps1 -Db D:\clickbench\hits.db -Out results/20261221/i9-10885H-windows.json

## Deviation from the POSIX protocol (documented, not hidden)

Windows has no `echo 3 > /proc/sys/vm/drop_caches`, so a strict cold run is not
possible on this platform. This entry instead records the first run as the cold
run and runs 2 and 3 as hot runs, in the same `[cold, hot, hot]` layout as
every other entry.

Consequence, stated plainly: the cold column here is a **process-cold,
page-cache-warm** measurement, which makes it **optimistic** versus a true cold
run on Linux. The hot columns are directly comparable. This entry should be
read with that caveat rather than presented as an apples-to-apples cold result.

`concurrent_qps` is `null`: DuckDB is embedded, one process per query, no
shared scheduler — the same reason the existing `duckdb` entry sets
`BENCH_CONCURRENT_DURATION=0`.

All 43 queries in `queries.sql` are byte-identical to `../duckdb/queries.sql`.
No query was altered.

## Result

`results/20261221/i9-10885H-windows.json`

| | |
|---|---|
| Machine | Intel Core i9-10885H (8C/16T, 2.4 GHz, laptop) |
| OS | Windows 11 |
| DuckDB | 2.0.1 (Python package) |
| Load time | 1230 s |
| Database size | 17.2 GB (zstd) |
| Source | single `hits.parquet`, 14.78 GB |

For reference, the same workload on the official `duckdb` entry
(`c6a.4xlarge`, 16 physical EPYC cores at 3.6 GHz) totals 25.0 s hot. This
laptop has 8 physical cores at 2.4 GHz, i.e. roughly one third of the available
compute, plus sustained-load thermal throttling — which is the dominant term in
the difference, not the engine.
