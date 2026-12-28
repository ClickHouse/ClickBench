# Running ClickBench timeseries

The benchmark runs one adapter at a time. Each adapter gets the full machine for
its load and query phases.

## Requirements

- Linux host with enough disk for the selected size profile
- Python 3
- Go for building `loadgen`
- Passwordless `sudo` access to write `3` to `/proc/sys/vm/drop_caches`
- A ClickHouse binary when either ClickHouse adapter is selected

Comparative runs use a dedicated machine. Do not run unrelated services on the
host. Adapters refuse to start when another benchmark server is listening on a
known port.

## Quick start

Fetch the current master binary into the binary cache:

```bash
mkdir -p .bin
curl -fSL -o .bin/clickhouse \
  "https://builds.clickhouse.com/master/aarch64/clickhouse?t=$(date +%s)"
chmod +x .bin/clickhouse
```

On an x86_64 host, use `amd64` in place of `aarch64`.

You can use a local build instead:

```bash
export BENCH_CH_BINARY=/path/to/ClickHouse/build/programs/clickhouse
```

Run the default `L` profile. It contains about 71.4 billion samples over 30
days:

```bash
./run.sh
```

Run a smaller local profile:

```bash
BENCH_SIZE=S ./run.sh
```

Run a one-hour Prometheus smoke test:

```bash
BENCH_DAYS=0.0415 BENCH_SIZE=S BENCH_SYSTEMS=prometheus ./run.sh
```

Select adapters with a comma-separated list:

```bash
BENCH_SYSTEMS=prometheus,clickhouse ./run.sh
```

See [WORKLOAD.md](WORKLOAD.md) for size profiles and query coverage.

## Run lifecycle

`run.sh` performs these steps:

1. Generate or reuse `dataset/manifest.json`.
2. Choose one shared `BENCH_TIME_SHIFT_S`.
3. Start one adapter.
4. Load the deterministic dataset.
5. Settle storage.
6. Measure storage.
7. Run the PromQL suite.
8. Write the result JSON.
9. Stop the adapter before the next system starts.

The adapter contract is in [ADDING_A_SYSTEM.md](ADDING_A_SYSTEM.md). Global
comparison rules are in [FAIRNESS.md](FAIRNESS.md). Each adapter README records
its ingest, settle, cache, correctness, and storage decisions.

## Load generator

Adapters use the Go loader in `loadgen/`. It rebuilds the dataset from
`dataset/manifest.json`.

Remote-write adapters use `--write-url` and `--connections`. Series are
sharded round-robin across connections. Each connection sends frames in
timestamp order. A bounded-skew barrier keeps shards within eight frames of
the slowest shard. The systems that ingest through Prometheus (Prometheus
and both Thanos systems) also pass `--max-skew-minutes 45`: Prometheus takes
samples more than one hour behind the newest one as out of order. They also pass
`--head-metrics-url`, and the loader then waits when Prometheus falls behind
with writing its blocks. See [the Prometheus adapter](prometheus/README.md#fairness-notes).

`--remote-write-version` selects the protobuf. The loader default is `1`
(`prometheus.WriteRequest`). Adapters that advertise Remote Write 2.0 pass
`2` (`io.prometheus.write.v2.Request`) unless `BENCH_REMOTE_WRITE_VERSION`
overrides them.

Current adapter defaults:

- Version 2: `prometheus`, `mimir`, `cortex`, `thanos`, `thanos-query-frontend`
- Version 1: `clickhouse`, `victoriametrics-single`,
  `victoriametrics-cluster`, `elasticsearch`

ClickHouse, VictoriaMetrics, and Elasticsearch do not advertise version 2.

Build and verify the loader:

```bash
make loadgen
make loadgen-test
make verify-loadgen
```

Run it directly:

```bash
loadgen/loadgen \
  --dataset-dir dataset \
  --write-url http://127.0.0.1:9090/api/v1/write \
  --connections 8 \
  --time-shift-ms 0
```

The loader reports its CPU time, average core use, load wall time, and
per-connection busy time. Adapters store these fields under `loader` in the
result JSON.

## Storage

Recorded single-host runs attach a 100 GiB gp3 root volume and a separate
gp3 data volume. The data volume is provisioned from
`sizes/<size>/config.json`: `volume_gib`, `iops`, and `throughput_mibps`. The
rate is the advertised EBS maximum of that size's instance type, capped by the
gp3 per-volume ceiling of 80000 IOPS and 2000 MiB/s. Read the values with
`python3 -m lib.scale_size disk --size <size>`. See
[FAIRNESS.md](FAIRNESS.md#storage-devices) for the table, the shared
ext4/`noatime` mount at `/mnt/timeseries`, and the rate that earlier boards
used.

The adapter README gives the capacity that adapter requires for each size
profile. Capacity must cover the peak write and settle footprint, not only the
final stored bytes.

Adapters create run-local data under `BENCH_DATA_PARENT` (default
`/var/tmp/timeseries` on a local host; `/mnt/timeseries` on EC2 after the
data volume mounts). Override with `BENCH_DATA_PARENT=/path`.

## Kept data and query-only runs

Set `BENCH_KEEP=1` to retain an adapter data directory. On EC2 launches from
`run-benchmark.sh`, `keep=1` also stops the instance instead of terminating it,
and leaves the data volume attached. Rerun queries with the same time shift:

```bash
BENCH_QUERY_ONLY=1 \
BENCH_DATA_DIR=/path/to/kept-data \
BENCH_TIME_SHIFT_S=<original-shift> \
BENCH_SYSTEMS=<adapter> \
./run.sh
```

The query-only run reuses load statistics from the kept run's `load.json`.
Set `BENCH_SETTLE_QUERY_ONLY=1` when the kept data must settle again before
queries.

## Environment reference

| Variable | Default | Meaning |
|---|---|---|
| `BENCH_SYSTEMS` | all standard adapters | Comma-separated adapter directories |
| `BENCH_SIZE` | `L` | Size profile: `S`, `M`, `L`, `XL`, or `XXL` |
| `BENCH_DAYS` | `30` | Dataset duration |
| `BENCH_SCALE` | profile value | Cardinality scale; also accepts a profile name |
| `BENCH_STEP` | profile value | Sample interval in seconds |
| `BENCH_RUN_DATE` | current UTC date | Shared result date in `YYYYMMDD` form |
| `BENCH_GEN_WORKERS` | half host CPUs | Frame-generation workers |
| `BENCH_LOAD_CONNECTIONS` | adapter default | Parallel load connections |
| `BENCH_REMOTE_WRITE_VERSION` | adapter default | Prometheus remote-write protobuf: `1` or `2` |
| `BENCH_TIME_SHIFT_S` | automatic | Shared timestamp shift |
| `BENCH_CH_BINARY` | `.bin/clickhouse`, then `PATH` | ClickHouse binary |
| `BENCH_STRICT` | `0` | Fail on query errors or unexpected value differences |
| `BENCH_KEEP` | `0` | Keep adapter data after the run; on EC2, stop the host instead of terminate |
| `BENCH_DATA_PARENT` | `/var/tmp/timeseries` locally; `/mnt/timeseries` on EC2 | Parent directory for `bench_mktemp_data` |
| `BENCH_QUERY_ONLY` | `0` | Skip load and query a kept data directory |
| `BENCH_DATA_DIR` | unset | Kept data directory |
| `BENCH_SETTLE` | `1` | Settle storage before measuring and querying |
| `BENCH_QUERY_PHASE_BEGIN_HOOK` | unset | Executable run before the first timed query |
| `BENCH_QUERY_PHASE_END_HOOK` | unset | Executable run after the last timed query |

Adapter-specific variables are documented in each adapter's `benchmark.sh`
header and README.
