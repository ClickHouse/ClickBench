# Cortex adapter

Pinned release: `cortex 1.21.1`, native linux binary for the host architecture (override with
`BENCH_CORTEX_VERSION`).

- Mode: monolithic (`-target=all`), filesystem blocks, `auth_enabled: false`
- Write: `POST /api/v1/push` with Remote Write 2.0 by default
  (`-distributor.remote-writev2-enabled=true`). Override with
  `BENCH_REMOTE_WRITE_VERSION=1`. Series-sharded parallel connections; default a quarter of the host cores, at most 8 (override with `BENCH_LOAD_CONNECTIONS`; long jittered backfills are memory-bound and may need fewer). `limits.out_of_order_time_window: 6h` covers the bounded cross-shard skew
- Query: `/prometheus/api/v1/query[_range]`
- Storage accounting: `cortex_filesystem_blocks` (`du` of the run's data dir)
- Resources: whole machine, server defaults (no caps)

Config: [`config/cortex.yaml`](config/cortex.yaml) (upstream single-process local blocks shape + raised ingestion limits for bulk load). The loader sends one dataset frame per push request; at the canonical scale=64 a frame is ~10M samples (~250 MB decompressed protobuf), so the config also raises `distributor.max_recv_msg_size`, the internal distributor to ingester gRPC message caps, and `distributor.remote_timeout`. The monolithic binary still routes pushes through loopback gRPC and all three default limits reject or time out oversized frames. Query-path gRPC client caps (`frontend_worker.grpc_client_config`) are raised to 300 MB so wide range responses are not rejected.

Long-range PromQL parity: `querier.query_ingesters_within: 744h` and
`querier.query_store_after: 0s` so 24h/7d/30d ranges are not truncated after a
bulk historical load. Avoid `/ingester/flush` after a full-dataset load; it can
hang the monolithic process.

Backfill memory: the dataset advances data time much faster than wall time, so
2h-range head blocks become compactable many times per wall minute. The config
sets `head_compaction_interval: 15s` and `head_compaction_concurrency: 4` so
block cutting keeps up with ingest, and the adapter starts the process with
`GOMEMLIMIT` at 85% of host RAM. Without both, a large backfill can grow the
ingester heap past a 32 GB host.

## Fairness notes

Settle is passive because `/ingester/flush` can hang or exhaust memory after a
bulk historical load. The adapter waits for
`cortex_ingester_memory_series` to reach zero, requires at least one compactor
run, and waits for planned compactions and group-compaction counters to become
idle. `BENCH_CORTEX_SETTLE_MAX_S` defaults to 14400 seconds.

The true-cold lifecycle restarts the monolithic process before each query.
No results-cache backend is configured.

Long-range queries include both ingesters and stored blocks. Returned series,
point counts, and values are compared with Prometheus.

Storage accounting includes filesystem blocks and the TSDB directory.
Recorded gp3 capacity is 750 GiB for `M` and 1536 GiB for `L`. Those boards ran
at the shared 12000 IOPS and 1000 MB/s rate. Later boards use the size profile
rate in [FAIRNESS.md](../FAIRNESS.md#storage-devices).

## Running

```bash
BENCH_SYSTEMS=cortex ./run.sh
```
