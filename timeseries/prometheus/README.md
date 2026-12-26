# Prometheus adapter

Pinned release: `prometheus 3.13.2`, native linux binary for the host architecture (override with
`BENCH_PROM_VERSION`).

- Write: remote-write receiver `POST /api/v1/write` with Remote Write 2.0
  (`io.prometheus.write.v2.Request`) by default. Override with
  `BENCH_REMOTE_WRITE_VERSION=1`. Series-sharded parallel connections; default a quarter of the host cores (override with `BENCH_LOAD_CONNECTIONS`): ingest is head-append bound, and on multi-week backfills higher counts outrun head compaction and grow TSDB head memory past physical RAM before the load completes. `storage.tsdb.out_of_order_time_window: 6h` covers the bounded cross-shard skew
- Query: `/api/v1/query[_range]`, with `--query.timeout=30m` and
  `--query.max-samples=5000000000`. The defaults (2m / 50M) are protective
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
  `BENCH_PROM_SETTLE_MAX_S`, default 10800s, elapses) before querying; the
  wait and head state at query start are recorded under `settle` in the
  result JSON
- Storage accounting: `prom_live_tsdb_dir` (live TSDB directory: WAL + head + any blocks)
- Resources: whole machine, server defaults otherwise (no caps)

## Fairness notes

At XL the loader pauses 150 ms after each frame (`loader.pace_ms`) and the WAL
is written uncompressed (`--no-storage.tsdb.wal-compression`). One Prometheus
thread writes the blocks, collects the head and checkpoints the WAL, and a
full-speed load at XL needs all of its time. Prometheus 3.17.0 fell behind
there: the head grew to more than 100 GiB, and the load took 9 hours or failed.
The uncompressed WAL is part of the reported data size. The other sizes keep the
default. The Thanos systems ingest through the same Prometheus settings.

Prometheus is the returned-value reference. The adapter raises
`--query.timeout` and `--query.max-samples` so protective shared-server limits
do not reject suite queries that fit the benchmark host.

Settle is passive. The adapter waits for the head to drain to its steady-state
span, `prometheus_tsdb_compaction_populating_block` to reach zero, any WAL
checkpoint to end, and `prometheus_tsdb_compactions_total` to remain unchanged
for the quiet window. `BENCH_PROM_SETTLE_MAX_S` defaults to 10800 seconds; only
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
