# Elasticsearch adapter

Pinned release: `elasticsearch 9.5.2`, native linux distribution for the host
architecture with bundled JDK (override with `BENCH_ES_VERSION`). Remote write
is generally available in 9.5. The native PromQL HTTP API remains a tech
preview. Storage uses time series data streams (TSDS).

- Mode: single node (`discovery.type: single-node`), loopback only, security
  off. Heap stays at ES default auto-sizing for load and settle. The server
  then restarts with a raised heap for the query phase (see
  "Query-phase knobs").
- Write: `POST /_prometheus/metrics/bench/api/v1/write` (Prometheus
  remote-write v1 into `metrics-bench.prometheus-default`), series-sharded
  parallel connections. Default is half the host cores (`BENCH_LOAD_CONNECTIONS`).
- Query: `/_prometheus/api/v1/query[_range]` (native PromQL)
- Storage accounting: `es_data_dir` (`du` of the node data dir: Lucene
  segments + translog). The data stream `_stats` docs, store bytes, and
  segment count are recorded in `data_size_detail`.
- Resources: whole machine. Host floors: `vm.max_map_count >= 262144`,
  `nofile >= 65535`, `nproc >= 4096`. The process runs as `ubuntu`.

Config: [`config/elasticsearch.yml`](config/elasticsearch.yml), rewritten per
run over the distribution's default config dir (which supplies default
`jvm.options` heap auto-sizing and logging).

The loader sends one dataset frame per remote-write request per connection.
At scale 64 with 8 connections a decoded frame is about 31 MB. Split frames
are about 15 MB. The `_prometheus` write endpoint checks
`http.max_protobuf_content_length` against both the compressed and the
decoded body. The default 8 MB cap is too small, so the config raises it to
64 MB. The write path reserves the full cap against the indexing-pressure
budget while a request body streams in. It then lowers the reservation to the
decoded size. One write-pool thread parses the protobuf, builds one CBOR
document per sample, and dispatches one bulk.

Since 9.6.0 the endpoint also caps the summed in-memory size of those
per-sample documents with `http.max_protobuf_expanded_content_length`
(default 100 MB). Each document copies its series labels, so a 15 MB request
expands well past 100 MB and is rejected with 413. The config sets it to 1 TB,
which turns the guard off as in 9.5. Heap is still bounded by request chunks
and the indexing-pressure budget.

`indexing_pressure.memory.limit` is 40% of heap (the ES default is 10%).
Whole frames rejected at 10% even with a 64 MB cap, because concurrent bulk
documents exceed that budget. `indices.memory.index_buffer_size` is 25%.

## Ingest tuning knobs

All server and loader ingest knobs are env-overridable. Defaults are the
committed values: `BENCH_ES_PROTOBUF_CAP` (64mb), `BENCH_ES_EXPANDED_CAP`
(1tb), `BENCH_ES_PRESSURE_LIMIT`
(40%), `BENCH_ES_INDEX_BUFFER` (25%), `BENCH_ES_TARGET_DOCS_PER_SHARD`
(200000000; alias `BENCH_ES_DOCS_PER_SHARD`), `BENCH_ES_SHARDS_PER_CPU` (4),
`BENCH_ES_MAX_SHARDS` (512), `BENCH_ES_FLUSH_THRESHOLD`,
`BENCH_ES_REQ_CHUNKS` (loadgen `--requests-per-frame`), and
`BENCH_LOAD_CONNECTIONS`. [`tools/sweep_es.sh`](../tools/sweep_es.sh) sweeps
combinations and records samples/sec plus GC, write-pool, indexing-pressure,
and merge telemetry per point.

Primary shard count is:

```text
shards = min(ceil(total_samples / BENCH_ES_TARGET_DOCS_PER_SHARD),
             BENCH_ES_SHARDS_PER_CPU * host_vcpus,
             BENCH_ES_MAX_SHARDS)
shards = max(shards, 1)
```

Approximate counts at the published sizes: S 6, M 32, L 64, XL 128, XXL 256.
The CPU and 512 caps prevent about 2140 primaries on XXL.

`BENCH_ES_REQ_CHUNKS` defaults to 2 for heap survival, not throughput.
Sweeps measured 1 and 2 as equal. At 1, whole frames keep a large share of
heap in in-flight ingest work. A 2026-07-30 30-day attempt OOM-killed the
server 64 minutes in. The heap dump dominators were pending shard bulks in
the transport response registry (7.1 GB, 45%) plus 3.4 M in-flight
`IndexRequest`s (2.6 GB), with 79 parent-breaker 429s before death. Each
connection posts its chunks sequentially, so 2 halves in-flight bytes.

## Query-phase knobs

Two settings fix failure modes the 2026-07-25 30-day run recorded (both
env-overridable; defaults are the committed values):

- `BENCH_ES_TS_TRUNCATION` (default `10000000`) sets
  `esql.query.timeseries_result_truncation_default_size`. The
  `_prometheus` query endpoints run PROMQL plans through ES|QL with no
  explicit LIMIT, so ES|QL's implicit time-series row limit applies. Its
  10,000-row default silently truncated 8 of the 15 answered queries in
  that run (recorded as cardinality mismatches, e.g. 10,000 of 1.39 M
  expected values on `s10`) while the response carried only a "results
  truncated due to limit" warning. Raised to the setting's 10 M ceiling.
  This is a protective query-cap raise per FAIRNESS.md, same category as
  Prometheus `--query.max-samples`.
- `BENCH_ES_HEAP` pins `-Xms`/`-Xmx` for the QUERY phase via a
  `jvm.options.d` drop-in after settle. Default: hosts with at most 64 GiB
  RAM use 75% of RAM, capped at `30g`. Larger hosts use 50% of RAM
  (about 64g on XL, 128g on XXL). `auto` keeps distribution auto-sizing.
  Hosts above 64 GiB lose compressed ordinary object pointers. They gain
  heap for large PromQL aggregations. `indices.breaker.total.limit` stays
  at the Elasticsearch default (95% of heap). A larger heap scales the
  breaker. Raising the percentage only reduces OOM protection.

  The heap must not be raised for load and settle. Those phases are
  page-cache bound. A 22 GB heap during load on the 32 GB class left about
  4 GB of cache. Lucene merge re-reads went to disk, and ingest collapsed
  about 5x (59% io-wait, old-gen GC churn). Auto sizing also keeps
  percentage-of-heap ingest budgets at the absolute sizes they were tuned
  at. The restart is cheap over flushed, settled shards. The page cache
  survives it. Cold queries stay honest (cold = first execution after a
  server start).

Both settings change the committed posture, so leaderboard numbers
recorded before them are not directly comparable to later runs. The
truncation raise makes previously truncated result sets complete.

## TSDS backfill template

A remote-write data stream auto-created by ES only accepts samples within
`index.look_back_time` of now (default hours, max 7d). The multi-week
historical dataset would be rejected. The adapter setup clones the built-in
`metrics-*.prometheus-*` index template component stack into a higher-priority
template scoped to `metrics-bench.prometheus-*`. It pins
`index.time_series.start_time` / `end_time` around the shifted dataset window,
then creates the data stream before loading.

The same template sets `number_of_shards` from the formula above. Every sample
is one document. Lucene hard-caps a shard at about 2.147 billion docs. The
built-in single primary cannot hold a benchmark-scale dataset. Replicas stay
0 on this single node. TSDS still uses automatic `index.dimensions` routing.

## Bulk-load posture

Following Elastic's "Tune for indexing speed" guide, the template applies a
bulk-load posture for the load: `index.refresh_interval: -1` and an async
translog (`durability: async`, 30 s sync, 2 GB flush threshold; 8 GB measured
19% slower). After the load the adapter resets the per-index overrides to
steady-state defaults, then refreshes and flushes the data stream before
storage accounting and queries. Background segment merging stays at server
defaults throughout.

## Tech-preview caveats

- Elastic's PromQL implementation does not yet cover the full language
  (e.g. vector-matching group modifiers, set operators, some label
  functions). Queries the engine rejects are recorded as errors in the
  results JSON and appear in the PromQL result comparison, the same
  way any other system's unsupported queries are treated.
- Instant queries are evaluated as a short range returning the latest
  sample, so returned timestamps can differ from Prometheus's eval-time
  convention. This may surface as fingerprint mismatches on instant panels
  and is reported in the comparison output.
- Elastic Important System Configuration floors are applied before start:
  `vm.max_map_count >= 262144`, process `nofile >= 65535`, and `nproc >= 4096`.
  Cloud-init runs as root, so the adapter sets them and then starts the
  process as `ubuntu` (Elasticsearch rejects root). Without that access the
  adapter warns and continues.

## Fairness notes

Elasticsearch server-like ingest defaults cannot finish this dataset fast
enough for a meaningful comparison. This exception applies only to
Elasticsearch ingest. The write path is still the native Prometheus
remote-write endpoint. The dataset is the same as every other adapter.

Modified ingest defaults and their scaling:

- `http.max_protobuf_content_length`: 64 MB (override `BENCH_ES_PROTOBUF_CAP`).
- `http.max_protobuf_expanded_content_length`: 1 TB, guard off as in 9.5
  (override `BENCH_ES_EXPANDED_CAP`).
- `indexing_pressure.memory.limit`: 40% of heap.
- `indices.memory.index_buffer_size`: 25% of heap.
- Load refresh disabled (`index.refresh_interval: -1`).
- Load translog async, 30 s sync, 2 GB flush threshold.
- Primary shards: `min(ceil(samples / 200000000), 4 * vCPU, 512)`, at least 1.
- Load connections: `ceil(vCPU / 2)`.
- Request chunks: 2 (`BENCH_ES_REQ_CHUNKS`).
- Settle wait cap: `BENCH_ES_SETTLE_MAX_S` defaults to 86400 seconds.
  Settle runs `_forcemerge?max_num_segments=1`, waits for the task, then
  refreshes.

Query runs still use true-cold restarts. The query-phase restart applies the
recorded heap formula. The request cache is not used as a benchmark result
cache. Warm runs can use operating-system and Lucene source-data caches.

The ES|QL time-series result limit is raised so it does not silently truncate
answerable range results. The parent real-memory circuit breaker remains
enabled at the Elasticsearch default of 95% of heap. Queries that exceed the
host memory budget are recorded as errors.

PromQL tech-preview gaps are recorded as query errors. Instant-query timestamp
and result-shape differences remain visible in the comparison output.

Storage accounting measures the node data directory, including Lucene
segments and translog. Data-stream document, store-byte, and segment counts
are recorded separately. Recorded gp3 capacity is 750 GiB for `M` and
1024 GiB for `L`. Those boards ran at the shared 12000 IOPS and 1000 MB/s rate.
Later boards use the size profile rate in
[FAIRNESS.md](../FAIRNESS.md#storage-devices).

GNU `timeout` for `run.sh` uses `timeout_s` in `sizes/<size>/config.json` when
the system list includes Elasticsearch: S 172800, M and L 604800, XL 1036800,
XXL 1814400. Other single-system subsets stay at 172800.

## Running

```bash
BENCH_SYSTEMS=elasticsearch ./run.sh
```
