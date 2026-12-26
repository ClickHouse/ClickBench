# Thanos adapter (sidecar topology, no object storage)

Runs [Thanos](https://thanos.io/) as a query layer over a stock Prometheus,
the sidecar deployment model:

```
bench_loader --(remote write)--> prometheus :19090  (ingest tier, own TSDB)
                                     ^
                                     | remote-read API
                          thanos sidecar :19091 (StoreAPI gRPC, no objstore)
                                     ^
                                     | StoreAPI gRPC
                           thanos query :19192  <-- lib/query_runner.py
```

- **Ingest** goes to Prometheus's native remote-write receiver with the
  exact posture of the `prometheus/` adapter: same pinned release (3.1.0),
  same config (plus the `replica="0"` external label the sidecar requires),
  same loader parallelism (a quarter of the host cores, at most 8), and Remote Write 2.0
  by default (`BENCH_REMOTE_WRITE_VERSION` overrides). The load numbers
  therefore mirror the Prometheus entry by construction; they are recorded
  for completeness, not as a Thanos-differentiating measurement.
- **Query** goes through `thanos query` -> sidecar StoreAPI -> Prometheus
  remote-read, with the Thanos PromQL engine by default. That query path --
  the gRPC hop plus the Thanos engine -- is what this entry actually
  measures over raw Prometheus.
- **No object storage.** The sidecar's optional block upload is not
  configured; the complete data footprint is Prometheus's live TSDB dir,
  reported as `prom_live_tsdb_dir`, identical accounting to the Prometheus
  entry.

## Why not `thanos receive` for ingest

Receive is Thanos's remote-write receiver. The benchmark does not use it.

Receive disables Prometheus TSDB append-pressure compaction and uses a wall-clock
head compact tick. This harness replays history much faster than that tick.
Unpaced loads fill in-memory heads and exhaust host RAM. A paced load (slice,
SIGTERM flush, restart) is unique to Receive.

The sidecar topology is the other canonical Thanos deployment. Ingest goes to
Prometheus. This entry measures the query-side StoreAPI hop and Thanos engine.

## Query-path guards

Two non-default flags turn host-threatening queries into recorded errors:

- `--no-query.partial-response` on the querier. The upstream default
  (partial responses ON) turns a store failure mid-query into an empty 2xx
  with a warning, which the harness would score as a successful empty
  result. Observed live on the receive topology: three 30d high-cardinality
  queries "succeeded" with zero series while the store lay OOM-killed.
  Disabled, the same failure is a query ERROR in the results.
- `--store.limits.request-samples=1e9` on the sidecar. StoreAPI requests
  estimated past ~1B samples abort as a clean gRPC error within seconds
  (the limit is enforced per-Send during streaming), so a host-killing
  query becomes an honest per-query error instead of taking the suite
  down. The suite's largest answerable query streams ~100M samples; the
  limit sits ~10x above that.
- `--store.response-timeout=5m` on the querier. The samples limit cannot
  catch a store that produces *nothing*: on the 30d high-cardinality
  queries, Prometheus's remote-read grinds in the selection phase without
  emitting a single frame. The first scale-64 recorded attempt hung one
  such query for 9.3 hours (`--query.timeout=30m` did not bound it),
  starved Prometheus until the sidecar's health probes failed, got the
  store evicted from the querier, and poisoned the two queries behind it
  with "No StoreAPIs available". With the timeout, the same query dies in
  ~5 minutes with a clean "failed to receive any data in 5m0s" error and
  the suite continues. Answerable queries stream frames continuously (the
  largest completes in seconds), so five minutes of total silence means
  stuck, not slow.

## Fairness notes

Ingest and settle are inherited from the
[`prometheus`](../prometheus/) adapter. Settle waits for the Prometheus head
to drain and compaction to become idle. `BENCH_THANOS_SETTLE_MAX_S` defaults
to 43200 seconds.

The true-cold lifecycle restarts Prometheus, sidecar, and query before each
request. No Thanos result cache is configured.

The Prometheus external `replica` label is declared as a replica label, so
deduplication removes it from returned series. Partial responses are disabled.
The Thanos engine is used by default, with per-query fallback for unsupported
expressions. Returned values are compared with Prometheus.

Storage accounting is the ingest Prometheus live TSDB directory. The sidecar
adds no durable storage because object storage is not configured. Recorded
gp3 capacity is 256 GiB for `M` and 1024 GiB for `L`. Those boards ran at the
shared 12000 IOPS and 1000 MB/s rate. Later boards use the size profile rate in
[FAIRNESS.md](../FAIRNESS.md#storage-devices).

## Knobs

All env knobs are documented in the header of `benchmark.sh`. The
interesting ones:

| Knob | Default | Notes |
|---|---|---|
| `BENCH_THANOS_VERSION` | `0.42.0` | Pinned thanos release |
| `BENCH_THANOS_PROM_VERSION` | `3.1.0` | Ingest-tier Prometheus, same pin as the prometheus adapter |
| `BENCH_THANOS_PROMQL_ENGINE` | `thanos` | S2 smoke A/B on a settled scale-8 dataset: 0.68x cold / 0.67x warm geomean vs the prometheus engine, up to 2.4x faster on heavy range aggregations, worst regression 1.14x on a trivial instant query, 29/29 fingerprints identical. Per-query fallback to the prometheus engine for unsupported expressions |
| `BENCH_THANOS_STORE_SAMPLES_LIMIT` | `1000000000` | Refuse-not-die guard, see above. `0` disables |
| `BENCH_THANOS_STORE_RESPONSE_TIMEOUT` | `5m` | Abort a query whose store sends no frame for this long, see above. `0` disables |
| `BENCH_THANOS_SETTLE_MAX_S` | `43200` | Same cap as the prometheus adapter; the settle IS the prometheus settle (the store is a stock Prometheus TSDB) |
| `BENCH_THANOS_STOP_MAX_S` | `600` | Graceful stop timeout for each topology process before forced cleanup |

## Running

```bash
BENCH_SYSTEMS=thanos ./run.sh
```

Supports the standard harness modes: `BENCH_LOAD_ONLY`, `BENCH_KEEP`,
`BENCH_QUERY_ONLY` + `BENCH_DATA_DIR` (restart over a kept dir replays the
WAL first, which can take minutes after a bulk load), `BENCH_SETTLE=0`.
