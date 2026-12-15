# PostgreSQL 18.7 on AtumOS 26.04 LTS — ClickBench Results

## Environment
- **OS:** AtumOS 26.04 LTS (`Linux 7.0.14-atumos`, x86_64)
- **Database:** Vanilla PostgreSQL 18.7 (official PGDG package, unmodified `ClickBench/postgresql/benchmark.sh` with `PGVERSION=18`)
- **Hardware:** Vultr Dedicated VX1 `vx1-g-8c-32g-480s` (8 Dedicated vCPUs AMD EPYC-Turin / 4 Cores 8 Threads, 32 GB RAM, 480 GB Local NVMe, `ewr`)
- **PostgreSQL config:** Generated unmodified by `ClickBench/postgresql/install` (`shared_buffers=8215695kB`, `effective_cache_size=24647085kB`, `max_parallel_workers=8`, `max_parallel_workers_per_gather=4`, `max_wal_size=32GB`, `work_mem=64MB`)

## Summary
- **Load time (99,997,497 rows + `VACUUM ANALYZE` + `sync`):** `509.315 s`
- **Startup time:** `0.137 s`
- **All 43 queries (3 runs each — 1 cold restart + 2 warm):** 43/43 completed, 0 errors
- **Concurrent QPS:** `0.060` (error ratio `0.000`)
- **Data size (official ClickBench `du -bcs` apparent bytes):** `106,490,714,394` bytes (`99.18 GiB`)
- **Physical allocated storage on disk (`du -s --block-size=1 /var/lib/postgresql/18/main`):** `35,164,156,928` bytes (`32.75 GiB`, **3.03×** smaller / 67.0% physical disk savings)
