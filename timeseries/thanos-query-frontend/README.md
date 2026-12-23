# Thanos with query-frontend splitting (separate entry)

Same binaries, same sidecar topology, same dataset and settle as the
[`thanos/`](../thanos/) entry, with `thanos query-frontend` added in front of
the querier:

```
bench_loader --(remote write)--> prometheus :19090  (ingest tier, own TSDB)
                                     ^
                                     | remote-read API
                          thanos sidecar :19091 (StoreAPI gRPC, no objstore)
                                     ^
                                     | StoreAPI gRPC
                           thanos query :19192
                                     ^
                                     | HTTP (range queries split)
                    thanos query-frontend :19193  <-- lib/query_runner.py
```

The adapter is [`thanos/benchmark.sh`](../thanos/benchmark.sh); this directory
holds a wrapper that sets `BENCH_THANOS_SYSTEM=thanos-query-frontend` and
`BENCH_THANOS_FRONTEND=1`.

## What it measures

The stock `thanos` entry cannot answer the 7d and 30d high-cardinality queries
on a 32 GB host: the sidecar buffers a single remote-read response for the whole
horizon and is killed or refused, which the board records as query errors. Query
Frontend cuts each range into `--query-range.split-interval` chunks (24h) and,
with `--query-range.max-query-parallelism=1`, runs them one at a time, so peak
RSS stays inside the host budget and those queries return.

This entry therefore measures the cost of that mitigation. It is not a faster
Thanos: a 30d range becomes 30 sequential sub-queries, so long-horizon latency
is substantially higher than a single unsplit request would be, and higher than
the other systems' single-request numbers on the same queries.

No response cache is configured; the harness measures latency against the live
stack, not cache hits.

## Fairness notes

Read this alongside [FAIRNESS.md](../FAIRNESS.md). Splitting changes the query
execution shape rather than raising a tuning constant, and no other system in
the suite decomposes one benchmark query into sequential and vertical shards:

- Mimir ships an equivalent capability (its own query-frontend with
  `split_queries_by_interval`) but runs monolithic here with no frontend, so it
  is not granted the same mechanism.
- Prometheus, VictoriaMetrics, Elasticsearch, and both ClickHouse entries answer
  each query as a single request.

That is why this is a separate entry and not a change to the `thanos` entry: the
stock topology's result, including the queries it cannot answer within the host's
memory budget, stays on the board next to this one. Do not read the two as a
before/after improvement of the same configuration, and do not compare this
entry's long-horizon latencies against other systems as like-for-like.

Ingest, settle, and storage accounting are inherited from
[`thanos`](../thanos/). The true-cold lifecycle also restarts the query
frontend before each query. No response cache is configured.

Storage is the ingest Prometheus live TSDB directory. The query frontend adds
no durable storage. Recorded gp3 capacity is 256 GiB for `M` and 1024 GiB for
`L`. Those boards ran at the shared 12000 IOPS and 1000 MB/s rate. Later boards
use the size profile rate in [FAIRNESS.md](../FAIRNESS.md#storage-devices).

## Fingerprint transparency

Two frontend range defaults are disabled so splitting does not silently change
results:

- `--no-query-range.align-range-with-step`. The default snapped range start and
  end outward to step multiples, shifting sample timestamps and adding a
  boundary point on ranges shorter than the split interval.
- `--no-query-range.request-downsampled`. The default could rewrite a request to
  a coarser resolution.

With both disabled, a query-only rerun over the 30-day dataset matched the direct
querier on every query the direct querier could answer, and matched the
Prometheus reference on 39 of 40 queries. The remaining query, `s19` (stddev by
namespace), produces the identical digest to the direct querier and differs only
from Prometheus, so it is the pre-existing Thanos engine difference, not a
splitting artifact.

One residual is expected by construction: where a query window exceeds the split
interval, a counter function (`rate`, `increase`, `delta`) can gain or lose one
boundary sample at a chunk boundary.

## Knobs

Every `BENCH_THANOS_*` knob from the [`thanos/`](../thanos/) adapter applies. The
two that define this entry are set by the wrapper and should not be overridden.

| Knob | Default | Notes |
|---|---|---|
| `BENCH_THANOS_SPLIT_INTERVAL` | `24h` | `--query-range.split-interval` |
| `BENCH_THANOS_MAX_QUERY_PARALLELISM` | `1` | Sequential chunks. The upstream default (14) fans them out and recreates the memory spike |
| `BENCH_THANOS_FRONTEND_PORT` | `19193` | Frontend HTTP port; `query_runner.py` targets this |

## Running

```bash
BENCH_SYSTEMS=thanos-query-frontend ./run.sh
```

Supports the standard harness modes: `BENCH_LOAD_ONLY`, `BENCH_KEEP`,
`BENCH_QUERY_ONLY` + `BENCH_DATA_DIR`, `BENCH_SETTLE=0`.
