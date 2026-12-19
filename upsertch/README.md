# UpsertCH ClickBench

The 2026-12-19 run used an Ubuntu 24.04 `c6a.4xlarge` (16 vCPU, 32 GiB RAM) with a 500 GiB `gp2` EBS data volume in `us-east-1`, matching the official ClickBench `c6a.4xlarge` configuration. The table uses the native `UpsertCH` storage engine with the same 5-column key as ClickHouse's `create.sql` and paged segment storage enabled (`SETTINGS upsertch_write_paged_segments = 1`), with no secondary indexes or projections (`"tuned": "no"`).

## Build & Reproduction

The public Developer Edition archive containing the same `UpsertCH` storage engine code (`f59af0a2499`, branch `perf/upsertch-where-raw-pages-20261219` in `ytk77/upsertCH`) is available at [https://rysert.com/download/](https://rysert.com/download/):

- Archive: `upsertch-developer-26.10.1.1-linux-x86_64-f0c790acc851b96f.tar.gz`
- Archive SHA-256: `f0c790acc851b96fc63a6770b3fe0ce1d282d1d08c59769eefa10b9ef8f9f716`
- Free 90-day / 16-CPU `developer.lic` is issued via email at [https://rysert.com/download/](https://rysert.com/download/). Keep it private and never commit it.
- The same archive is also served at `https://rysert.com/api/personal?arch=x86_64` (verify the SHA-256 before running, as the URL may point to a newer release over time).

> **Note:** The timed 2026-12-19 run used the matching unlicensed build from commit `f59af0a2499` (stripped SHA-256 `bce8eb59a45ac7822d0210efd4bc70fe9e3d65f041a46b1bd3746ad0ad0b9ce1`). The published Developer Edition archive above is built from the same `StorageUpsertCH.cpp` implementation with offline Ed25519 license verification added only at DDL/write entry points (zero overhead on `SELECT`).

## Dataset & Key Choice

The official `hits_compatible/hits.tsv.gz` contains `99,997,497` rows (`74,807,831,229` bytes decompressed). Four `WatchID` values occur twice with different `EventTime` and row contents. Using:

```sql
ENGINE = UpsertCH
UNIQUE KEY (CounterID, EventDate, UserID, EventTime, WatchID)
SETTINGS upsertch_write_paged_segments = 1;
```

preserves all `99,997,497` rows (`99,997,493` distinct `WatchID`s) and matches the key order of `clickhouse/create.sql`.

## Steps

On an isolated Ubuntu 24.04 x86-64 instance (`c6a.4xlarge`, 16 vCPU, 500 GiB `gp2` volume writable by the benchmark user) with `curl`, `tar`, `gzip`, `python3`, `taskset`, `sha256sum`, and passwordless `sudo` for dropping Linux page cache:

```bash
curl -fL 'https://rysert.com/api/personal?arch=x86_64' -o release.tar.gz
echo 'f0c790acc851b96fc63a6770b3fe0ce1d282d1d08c59769eefa10b9ef8f9f716  release.tar.gz' | sha256sum -c -
tar -xzf release.tar.gz
(cd upsertch-developer-26.10.1.1-linux-x86_64 && sha256sum -c SHA256SUMS)
./download-hits.sh

export UPSERTCH_BINARY="$PWD/upsertch-developer-26.10.1.1-linux-x86_64/upsertch"
export UPSERTCH_LICENSE="$HOME/private/developer.lic"
export UPSERTCH_RUN_DIR=/data/clickbench/benchmark-data
chmod 600 "$UPSERTCH_LICENSE"

./benchmark.sh > benchmark.log 2>&1
python3 make-result.py benchmark.log result.csv "$(date -u +%F)" > result.json
```

The harness loads the single decompressed `hits.tsv`, flushes writes, measures 3 cold starts, executes all 43 official ClickBench queries × 3 tries (stop + Linux page-cache drop + restart before try 1; hot tries 2 & 3; query cache disabled; NO `FORMAT Null`), and runs a 10-connection × 600 s concurrent QPS test.

## 2026-12-19 Summary (`c6a.4xlarge`, 500 GiB `gp2`)

- `load_time`: `339.762 s`
- `data_size`: `15,420,090,790` bytes (`system.tables.total_bytes`, live files including WAL)
- `startup_time`: `1.359 s` (median of 3 cold starts)
- `concurrent_qps`: `1.432` (`concurrent_error_ratio`: `0.000`)
- Loaded rows: `99,997,497` (`99,997,493` distinct `WatchID`s)
- All 43 × 3 query timings completed with 0 errors and 0 nulls (cold sum `114.068 s`, hot-best sum `25.381 s`).
