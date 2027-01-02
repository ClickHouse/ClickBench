# UpsertCH ClickBench

The benchmark runs on an Ubuntu 24.04 `c6a.4xlarge` (16 vCPU, 32 GiB RAM) with a 500 GiB `gp2` EBS data volume in `us-east-1`, matching the official ClickBench `c6a.4xlarge` configuration. The table uses the native `UpsertCH` storage engine with the same 5-column key as ClickHouse's `create.sql` and paged segment storage enabled (`SETTINGS upsertch_write_paged_segments = 1`), with no secondary indexes or projections (`"tuned": "no"`).

## Build & Reproduction

The pinned public release archive is hosted on GitHub Releases:

- Release: [v26.10.1.1-20261221](https://github.com/rysert-llc/upsertch/releases/tag/v26.10.1.1-20261221)
- Archive: `upsertch-personal-26.10.1.1-linux-x86_64-291a4fb71ce6aeed.tar.gz`
- URL: `https://github.com/rysert-llc/upsertch/releases/download/v26.10.1.1-20261221/upsertch-personal-26.10.1.1-linux-x86_64-291a4fb71ce6aeed.tar.gz`
- Archive SHA-256: `291a4fb71ce6aeed02bfbde79b4ab1db5ed408d0817056945fbdc4b676a36419`
- Free 90-day / 16-CPU `developer.lic` is issued via email at [https://rysert.com/download/](https://rysert.com/download/). Keep it private and never commit it.

`install` automatically downloads the pinned archive, verifies its SHA-256 (and the inner `SHA256SUMS`), and installs the binary into `./upsertch-bin/upsertch`. Only `UPSERTCH_LICENSE` is required from the environment (similar to `kdb/install`).

## Dataset & Key Choice

The official `hits_compatible/hits.tsv.gz` is downloaded automatically via `BENCH_DOWNLOAD_SCRIPT=download-hits-tsv` and contains `99,997,497` rows (`74,807,831,229` bytes decompressed). Four `WatchID` values occur twice with different `EventTime` and row contents. Using:

```sql
ENGINE = UpsertCH
UNIQUE KEY (CounterID, EventDate, UserID, EventTime, WatchID)
SETTINGS upsertch_write_paged_segments = 1;
```

preserves all `99,997,497` rows (`99,997,493` distinct `WatchID`s) and matches the key order of `clickhouse/create.sql`.

## Steps

On an isolated Ubuntu 24.04 x86-64 instance (`c6a.4xlarge`, 16 vCPU, 500 GiB `gp2` volume writable by the benchmark user) with `curl`, `tar`, `python3`, `taskset`, `sha256sum`, and passwordless `sudo` for dropping Linux page cache:

```bash
export UPSERTCH_LICENSE="$HOME/private/developer.lic"
chmod 600 "$UPSERTCH_LICENSE"

cd upsertch
./benchmark.sh > benchmark.log 2>&1
```

Optional overrides: `UPSERTCH_BINARY` (default `$PWD/upsertch-bin/upsertch`) and `UPSERTCH_RUN_DIR` (default `$PWD/run`).

The harness downloads `hits.tsv` via `../lib/download-hits-tsv`, loads the single decompressed file, flushes writes, measures 3 cold starts, executes all 43 official ClickBench queries × 3 tries (stop + Linux page-cache drop + restart before try 1; hot tries 2 & 3; query cache disabled; NO `FORMAT Null`), and runs a 10-connection × 600 s concurrent QPS test.

## 2026-12-21 Summary (`c6a.4xlarge`, 500 GiB `gp2`)

Run unattended on a fresh Ubuntu 24.04 `c6a.4xlarge` (500 GiB `gp2` root volume) with only `UPSERTCH_LICENSE` set, using the public release [v26.10.1.1-20261221](https://github.com/rysert-llc/upsertch/releases/tag/v26.10.1.1-20261221) (`291a4fb71ce6aeed02bfbde79b4ab1db5ed408d0817056945fbdc4b676a36419`) and the scripts in this directory.

- `load_time`: `339.376 s`
- `data_size`: `15,420,090,790` bytes (`system.tables.total_bytes`, live files including WAL)
- `startup_time`: `3.492 s` (median of 3 cold starts)
- `concurrent_qps`: `1.523` (`concurrent_error_ratio`: `0.000`)
- Loaded rows: `99,997,497` (`99,997,493` distinct `WatchID`s)
- All 43 × 3 query timings completed with 0 errors and 0 nulls (cold sum `128.352 s`, hot-best sum `25.090 s`).
