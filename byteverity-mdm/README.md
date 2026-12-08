# ByteVerity MDM v6.0

- **Product Website:** https://byteverity.github.io/byteverity-mdm
- **Documentation:** https://byteverity.github.io/byteverity-mdm/docs/
- **SQL Dialect Reference:** https://byteverity.github.io/byteverity-mdm/docs/sql-reference.md
- **Downloads & Cryptographic Verification:** https://byteverity.github.io/byteverity-mdm/downloads/

## Overview
ByteVerity MDM v6.0 (M4.2) is a portable, single-node C++20 analytical SQL server built around:
- Direct Parquet-to-`.mdm50` canonical quotient columnar compilation (`mdm60-compile`, zero Python dependency, ~5.77 GiB on-disk for ClickBench 100M).
- Automatic physical-RAM and cgroup v2 memory governance (`MemoryLedger`) with kernel RSS reconciliation (`PRAGMA MEMORY_RECONCILE`), adaptive slot admission, and zero-swap out-of-core execution from `t3a.small` (2 GiB) up to 1B-row concurrent workloads (`c6a.4xlarge`, 14.74 GiB peak VmHWM).
- Formally verified 0.0-ULP permutation-invariant parallel binary64 aggregation and exact 128-bit `DECIMAL` arithmetic.
- WAL/MVCC durability, multi-table SQL joins, and concurrent serving over a streaming Unix domain socket (`mdm60-client`).
- Portable `linux-x86_64` (`x86-64-v3`, zero AVX-512) and `linux-arm64` (`ARMv8.2-A` / AWS Graviton4) Ed25519-signed release binaries.

## Running
```bash
cd byteverity-mdm
./benchmark.sh
```

## Licensing
- Evaluation binaries are provided free for public benchmarking & non-production evaluation (Schedule C) and personal non-commercial use (Schedule A) under the [ByteVerity Software & Evaluation Licence v1.0](https://byteverity.github.io/byteverity-mdm/license.html) (contact: `mohit@byteverity.com`).
- All benchmark scripts and SQL files in this directory are MIT-licensed.
