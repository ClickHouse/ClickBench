# PostgreSQL 18.7 on AtumOS 26.04 LTS — ClickBench Results

## Availability & Proprietary Notice
**AtumOS 26.04 LTS** (`Linux 7.0.14-atumos`, x86_64) is a **proprietary commercial operating system** (`"proprietary": "yes"`). Raw OS disk images and kernel binaries are not publicly distributed. ClickHouse maintainers who wish to verify these results independently may request hosted evaluation access to a test environment running AtumOS 26.04 LTS + PostgreSQL 18.7.

## Environment & Filesystem Settings
- **OS:** AtumOS 26.04 LTS (`Linux 7.0.14-atumos`, x86_64)
- **Filesystem & Mount Options:** AtumOS's proprietary built-in default root filesystem with **out-of-the-box default settings** (`rw,relatime`, zero custom mount flags, zero manual filesystem tuning). Transparent lossless storage compression is enabled by default on AtumOS root volumes, which reduces physical disk reads and writes for standard unmodified Linux applications.
- **Hardware:** Vultr Dedicated VX1 `vx1-g-8c-32g-480s` (8 dedicated AMD EPYC-Turin vCPUs / 4 Cores 8 Threads, 32 GB RAM, 480 GB Local NVMe, `ewr`)
- **Database:** Vanilla PostgreSQL 18.7 (official PGDG package, unmodified)
- **PostgreSQL Configuration:** Standard configuration generated automatically by `ClickBench/postgresql/install` (`shared_buffers=8215695kB`, `effective_cache_size=24647085kB`, `max_parallel_workers=8`, `max_parallel_workers_per_gather=4`, `max_wal_size=32GB`, `work_mem=64MB`, `tuned: "no"`)

## Execution Procedure (On an AtumOS 26.04 LTS Host)
All schema creation, loading, cold/warm query cycles (with full PostgreSQL restarts and OS cache drops between cold runs), and concurrent QPS measurements were executed using the unmodified `ClickBench/postgresql/benchmark.sh` driver with `PGVERSION=18`:

```bash
cd ClickBench/postgresql
PGVERSION=18 ./benchmark.sh
```

*(Because AtumOS cannot be installed via an Ubuntu package script on a stock Ubuntu EC2 runner, this directory omits `install`/`benchmark.sh` and follows the proprietary/manual entry structure.)*

## Summary
- **Load time (99,997,497 rows + `VACUUM ANALYZE` + `sync`):** `509.315 s`
- **Startup time:** `0.137 s`
- **Queries (43 queries x 3 runs — 1 true cold restart + 2 warm):** 43/43 completed, 0 errors
- **Concurrent QPS:** `0.060` (error ratio `0.000`)
- **Official ClickBench `data_size` (`du -bcs` apparent bytes):** `106,490,714,394` bytes (`99.18 GiB`)
- **Physical allocated storage on disk (`du -s --block-size=1 /var/lib/postgresql/18/main`):** `35,164,156,928` bytes (`32.75 GiB`, **3.03x** smaller / 67.0% physical disk savings)
