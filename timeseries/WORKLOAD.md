# ClickBench timeseries workload

The benchmark generates one deterministic time-series dataset and runs the same
PromQL suite against every adapter.

## Size profiles

A size profile sets cardinality and sample interval.

| Size | Scale | Step | Machine | Approximate series | Approximate samples at 30 days |
|---|---:|---:|---|---:|---:|
| `S` | 1 | 15s | `m7g.xlarge` | 7,512 | 1.30 billion |
| `M` | 32 | 15s | `m7g.2xlarge` | 206,000 | 35.7 billion |
| `L` | 64 | 15s | `m7g.4xlarge` | 413,000 | 71.4 billion |
| `XL` | 128 | 10s | `m7g.8xlarge` | 825,000 | 214 billion |
| `XXL` | 256 | 10s | `m7g.16xlarge` | 1.65 million | 428 billion |

`BENCH_SIZE=<size>` sets scale, step, and the allocated machine from
`sizes/<size>/config.json`. A profile name is also accepted by
`BENCH_SCALE`. An explicit numeric scale or step overrides the profile value.
Numeric scale 256 resolves to the single-host `XXL` profile.

The default is `L` for 30 days. Long-horizon range queries scale their working
set with cardinality.

## Dataset

The generator creates Kubernetes-shaped metrics from cAdvisor,
kube-state-metrics, node-exporter, kubelet, and related sources. The label sets
support the joins and aggregations used by common mixins and dashboards.

Each series has:

- a stable seeded phase offset within the sample interval
- a seeded sub-second timestamp variation
- strictly increasing timestamps
- seeded values that are identical across runs

The phase and variation remain inside each sample interval. A manifest and
time shift therefore produce the same timestamps, labels, and float64 values
for every adapter.

`generate.py` writes only a manifest by default. `--write-frames` and
`--write-jsonl` materialize small datasets for inspection. The generator
refuses those modes above 50 million samples.

## Determinism checks

The Python generator is the reference implementation. The Go loader rebuilds
frames from the manifest during a run.

`make verify-loadgen` compares canonical streams from both implementations.
The check sorts labels, records timestamps in milliseconds, preserves exact
float64 bits, and compares SHA-256 hashes. It checks the default 240-step
dataset and samples from the beginning, middle, and end of a 30-day `S`
dataset.

## Query suite

The suite contains 40 queries in [`queries.promql`](queries.promql). Each query
comes from a dashboard panel, recording rule, alert rule, or PromQL compliance
template. Its `source:` field contains a commit-pinned link to the source
expression.

| Class | Horizon | Request | Workload shape |
|---|---|---|---|
| Rules | `rule` | instant | Short windows, joins, label functions, and set operators |
| Stat panels | `stat` | instant | Long lookbacks and counter checks |
| Summary dashboards | `30m` | range, 15s step | Medium-cardinality summaries |
| Summary dashboards | `6h` | range, 60s step | Fleet summaries and ranking |
| Summary dashboards | `24h` | range, 60s step | Fleet-wide readers and offsets |
| Detail dashboards | `7d` | range, 5m step | Long windows and histograms |
| Detail dashboards | `30d` | range, 15m step | Month-long dashboard panels |
| Challenge | `30d-hc` | range, 15m step | High-cardinality month-long panels |

All systems receive the same instant evaluation times, range boundaries, and
steps. Query requests use only `/api/v1/query` and `/api/v1/query_range`.
They send `Accept-Encoding: identity`, so every system returns an uncompressed
response: the client runs on the same host, and the timed latency should not
include compressing and decompressing the result.

## Horizon reporting

Each horizon has its own latency geometric mean and relative-score bucket.
Absolute milliseconds do not mix horizons.

The overall relative score gives each query one ratio. A short instant query
and a 30-day range query therefore have equal weight as ratios, not as raw
milliseconds. See [RESULTS.md](RESULTS.md) for scoring.

## Timestamp shift

The manifest uses a fixed historical window. `run.sh` selects one
`BENCH_TIME_SHIFT_S` and applies it to both samples and queries. All adapters
in the invocation use that value.

Query-only reruns must reuse the original shift. A different shift would move
the query windows away from the loaded data.
