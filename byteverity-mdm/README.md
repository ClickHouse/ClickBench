# ByteVerity MDM v6.0 (M4.2.1)

- **Product Website:** https://byteverity.github.io/byteverity-mdm/
- **Documentation:** https://byteverity.github.io/byteverity-mdm/docs/
- **SQL Dialect Reference:** https://byteverity.github.io/byteverity-mdm/docs/sql-reference.md
- **Signed Release (`v6.0-m4.2.1`, `x86_64` & `arm64`):** https://github.com/byteverity/byteverity-mdm/releases/tag/v6.0-m4.2.1

## Overview
ByteVerity MDM v6.0 (M4.2.1) is a portable, single-node C++20 analytical SQL server built around:
- Direct Parquet-to-`.mdm50` columnar compilation (`mdm60-compile`, zero Python dependency).
- Automatic physical-RAM and cgroup v2 memory governance (`MemoryLedger`) with kernel RSS reconciliation (`PRAGMA MEMORY_RECONCILE`) and zero-swap out-of-core execution down to `t3a.small` (2 GiB) and up to 1B-row concurrent workloads.
- Exact 128-bit `DECIMAL` arithmetic, WAL/MVCC durability, multi-table SQL joins, and concurrent serving over a streaming Unix domain socket (`mdm60-client`).
- Portable `linux-x86_64` (`x86-64-v3`, `ZMM=0`, `GLIBC <= 2.38`) and `linux-arm64` (`ARMv8.2-A`, `GLIBC <= 2.38`) Ed25519-signed release binaries.

## Untuned Default Execution (`M4.2.1`)
- All load-time aggregate metadata shortcuts (`COUNT(DISTINCT)` dictionary entry counts, per-stripe `SUM`/`AVG` sums, and `nz_count` non-zero counts) are **disabled by default** (`MDM_LOAD_AGG_SHORTCUTS=0`).
- Only standard stored row counts (`Q1 COUNT(*)`) and per-stripe `MIN`/`MAX` zone-maps (`Q7` and stripe pruning) are used by default; `Q2`–`Q6` and `Q29` scan actual column stripes from disk cold after page-cache drop.

## Running
```bash
cd byteverity-mdm
./benchmark.sh
```

## Licensing
- Evaluation binaries are provided free for public benchmarking & non-production evaluation (Schedule C) and personal non-commercial use (Schedule A) under the [ByteVerity Software & Evaluation Licence v1.0](https://byteverity.github.io/byteverity-mdm/license.html) (`mohit@byteverity.com`).
- All benchmark scripts and SQL files in this directory are MIT-licensed.
