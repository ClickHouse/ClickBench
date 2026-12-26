# Prometheus adapter

Pinned release: `prometheus 3.13.2`, native linux binary for the host architecture (override with
`BENCH_PROM_VERSION`).

- Write: remote-write receiver `POST /api/v1/write` with Remote Write 2.0
  (`io.prometheus.write.v2.Request`) by default. Override with
  `BENCH_REMOTE_WRITE_VERSION=1`. Series-sharded parallel connections; default a quarter of the host cores, at most 8 (override with `BENCH_LOAD_CONNECTIONS`): ingest is head-append bound, and on multi-week backfills higher counts outrun head compaction and grow TSDB head memory past physical RAM before the load completes. `storage.tsdb.out_of_order_time_window: 6h` covers the bounded cross-shard skew
- Query: `/api/v1/query[_range]`, with `--query.timeout=2h` and
  `--query.max-samples=20000000000`. The defaults (2m / 50M) are protective
  per-query caps for shared production servers, not capability limits: the
  30d range queries at scale=16 legitimately load ~1.1B samples and take
  2-4.5 minutes (peak query RSS ~17 GB), and other systems run the same
  queries without equivalent caps. Raising the guards lets Prometheus answer
  every query in the set; latency still tells the story
- Post-load settle: an accelerated backfill (30 days in ~30 minutes) outruns
  head compaction, so without a wait, queries would scan a multi-day
  uncompacted head instead of compacted blocks — `t4_1h` queries measured
  45 s against the undrained head vs 0.13 s against compacted blocks. The
  adapter waits until the head min time is within 3h of the window end (or
  `BENCH_PROM_SETTLE_MAX_S`, default 43200s, elapses) before querying; the
  wait and head state at query start are recorded under `settle` in the
  result JSON
- Storage accounting: `prom_live_tsdb_dir` (live TSDB directory: WAL + head + any blocks)
- Resources: whole machine, server defaults otherwise (no caps)

## Fairness notes

Every size runs with the same settings. One Prometheus thread writes the blocks,
collects the head and checkpoints the WAL, and a full-speed load can need more
than all of its time. The head then grows until the memory is full. The loader
therefore reads the time span of the head from `/metrics`. It stops when
the span passes 8 hours, and goes on when it is back at 3 hours, where
Prometheus has no block left to write. This wait is part of the load time, and
the result reports it as `loader.head_wait_s`. The Thanos systems ingest in the
same way.

The WAL is written uncompressed (`--no-storage.tsdb.wal-compression`), so that
the checkpoints take less of the time of that thread. The WAL is part of the
reported data size.

Prometheus is the returned-value reference. The adapter raises
`--query.timeout` and `--query.max-samples` so protective shared-server limits
do not reject suite queries that fit the benchmark host.

Settle is passive. The adapter waits for the head to drain to its steady-state
span, `prometheus_tsdb_compaction_populating_block` to reach zero, any WAL
checkpoint to end, and `prometheus_tsdb_compactions_total` to remain unchanged
for the quiet window. `BENCH_PROM_SETTLE_MAX_S` defaults to 43200 seconds; only
a checkpoint that is still being written extends the wait past it, because
Prometheus cannot stop before it ends.

The true-cold lifecycle restarts Prometheus before each query. Prometheus has
no configured query result cache. Storage is the complete live TSDB directory,
including WAL, head, and blocks.

Recorded gp3 capacity is 256 GiB for `M` and 1024 GiB for `L`. Those boards ran
at the shared 12000 IOPS and 1000 MB/s rate. Later boards use the size profile
rate in [FAIRNESS.md](../FAIRNESS.md#storage-devices).

## Running

```bash
BENCH_SYSTEMS=prometheus ./run.sh
```
