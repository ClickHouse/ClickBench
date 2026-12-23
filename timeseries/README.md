# ClickBench timeseries

https://benchmark.clickhouse.com/timeseries/

The timeseries benchmark compares time-series ingest and PromQL across
systems.

It lives in the `timeseries/` directory of
[ClickHouse/ClickBench](https://github.com/ClickHouse/ClickBench).

## Overview

Every adapter:

1. Ingests the same deterministic dataset through the system's online write
   path.
2. Answers the same PromQL suite through `/api/v1/query` and
   `/api/v1/query_range`.
3. Reports ingest throughput, stored bytes, and query latency.
4. Checks whether the system returns the same series and values as Prometheus.

Each recorded single-host run uses a dedicated machine. `run.sh` runs one
adapter at a time.

## Goals

The benchmark measures:

- sustained historical ingest through supported server APIs
- query latency over settled data
- cold and warm query behavior
- stored bytes per sample
- PromQL coverage and returned-value differences

The dataset and query suite are deterministic. Results retain binary versions,
machine labels, timing posture, storage accounting, and query fingerprints.

## Limitations

The benchmark is not a production sizing calculator. It tests one generated
dataset and one query suite.

Single-host boards use native binaries on one machine. They do not measure
multi-tenant isolation, network-attached storage, availability, or operational
cost.

Some systems implement query languages that extend or differ from PromQL.
Those differences are reported with the results and described in the adapter
README.

## Quick start

Run the commands in this and the other documents from the `timeseries/`
directory.

Fetch the current master binary and run the default `L` profile:

```bash
mkdir -p .bin
curl -fSL -o .bin/clickhouse \
  "https://builds.clickhouse.com/master/aarch64/clickhouse?t=$(date +%s)"
chmod +x .bin/clickhouse
./run.sh
```

On an x86_64 host, use `amd64` in place of `aarch64`.

Run a smaller Prometheus smoke test:

```bash
BENCH_DAYS=0.0415 BENCH_SIZE=S BENCH_SYSTEMS=prometheus ./run.sh
```

See [RUNNING.md](RUNNING.md) for requirements, adapter selection, environment
variables, kept data, and query-only runs.

## Architecture

```text
generate.py  ->  dataset/manifest.json
     |
     v
run.sh  (shared timestamp shift, one adapter at a time)
     |
     v
loadgen  ->  online write API  ->  settled system
                                     |
                                     v
                              PromQL query runner
                                     |
                                     v
<adapter>/results/<size>/<date>/<machine>.json
                                     |
                                     v
lib/site_build.py  ->  index.html + <size>/dashboard.json (benchmark.clickhouse.com/timeseries/)
```

## Rules and contributions

[FAIRNESS.md](FAIRNESS.md) defines the rules shared by all adapters. Each
adapter README records system-specific ingest, settle, cache, correctness, and
storage decisions.

[ADDING_A_SYSTEM.md](ADDING_A_SYSTEM.md) defines the adapter contract and
checklist. New ingest paths or query decomposition methods use separate
leaderboard entries.

The stats object reports the loader's own CPU use over the load window
(`loader_cpu_user_s`, `loader_cpu_sys_s`, `loader_avg_cores`, with
`load_wall_s` as the denominator) plus per-connection busy time
(`shard_post_s`), and adapters copy it into the result JSON under `loader`.
Use it to check the loader is not the bottleneck and to size
`BENCH_GEN_WORKERS` / `BENCH_LOAD_CONNECTIONS`.

## Systems included

- [Prometheus](prometheus/)
- [ClickHouse](clickhouse/)
- [Mimir](mimir/)
- [Cortex](cortex/)
- [VictoriaMetrics single-node](victoriametrics-single/)
- [VictoriaMetrics cluster](victoriametrics-cluster/)
- [Elasticsearch](elasticsearch/)
- [Thanos](thanos/)
- [Thanos with query frontend](thanos-query-frontend/)

The ClickHouse adapters share a table schema but use different ingest paths.
The VictoriaMetrics adapters use different process topologies. The Thanos
entries differ in whether the query frontend splits range requests. Each
difference has its own leaderboard entry.

## Documentation

- [Running the benchmark](RUNNING.md): setup, lifecycle, load generator, storage,
  and environment variables
- [Workload](WORKLOAD.md): size profiles, dataset generation, query classes,
  and determinism
- [Results](RESULTS.md): result JSON files, scoring, returned-value checks,
  local site build, and run comparisons
- [Fairness policy](FAIRNESS.md): rules shared by every adapter
- [Adding an adapter](ADDING_A_SYSTEM.md): implementation contract

## Credits

The latency summary follows
[ClickBench](https://github.com/ClickHouse/ClickBench): three executions,
first-run cold latency, best later-run warm latency, and relative-time scoring.

The load generator draws from
[prometheus-community/avalanche](https://github.com/prometheus-community/avalanche).
The benchmark uses fixed historical windows and seeded Kubernetes-shaped series
so every adapter receives the same data and query ranges.
