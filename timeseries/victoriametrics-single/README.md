# VictoriaMetrics single-node adapter

Pinned release: `victoria-metrics 1.149.0`, native linux binary for the host architecture
(override with `BENCH_VM_VERSION`).

- Mode: single-node (`victoria-metrics-prod`)
- Write: `POST /api/v1/write`, series-sharded parallel connections; default all host cores (override with `BENCH_LOAD_CONNECTIONS`); VM accepts out-of-order data without configuration and its memory stays flat during backfill
- Query: `/api/v1/query[_range]`
- Storage accounting: `vm_data_dir` (`du` of `-storageDataPath`)
- Resources: whole machine, server defaults (no caps)

Leaderboard entry: `victoriametrics-single`. The cluster topology is a
separate entry under `victoriametrics-cluster/`.

After load, the adapter calls `/internal/force_flush` so samples are queryable
and land on disk before size measurement, then `/internal/force_merge` and waits
for merges to finish. The completion checks are under [Fairness notes](#fairness-notes).

Flags: `-search.latencyOffset=0s` so range queries are not truncated by the
default 30s latency offset (keeps 30d point counts aligned with Prometheus).
`-maxInsertRequestSize=134217728` (128 MiB) so scale≥16 frames (~62 MiB
unpacked at scale 16) are accepted. `-search.maxSamplesPerQuery` defaults to
`500000000000` at every size
(override with `BENCH_VM_MAX_SAMPLES_PER_QUERY`), with
`-search.maxQueryDuration=2h` (override with `BENCH_VM_QUERY_TIMEOUT`), so the class-C 30d scans are answered instead
of rejected with HTTP 422. This follows the protective-cap policy in
[`FAIRNESS.md`](../FAIRNESS.md).
`-search.maxWorkersPerQuery` is the number of vCPUs. The default is the same up to
32 vCPUs, and stays at 32 above that.
MetricsQL `rate()` semantics still differ from PromQL; those show as `≈` in
the compare matrix, not as load failures.

## Fairness notes

Settle calls `/internal/force_flush`, then `/internal/force_merge`. After a
30-second scheduling grace, the adapter requires
`vm_active_force_merges == 0` and `vm_active_merges == 0` on two consecutive
polls. `BENCH_VM_SETTLE_MAX_S` defaults to 14400 seconds.

The true-cold lifecycle restarts `victoria-metrics-prod` before each query.
`-search.disableCache` disables the query result cache. Source data can use
the operating-system page cache during warm runs.

`-search.latencyOffset=0s` aligns range points with Prometheus. MetricsQL
`rate` and lookbehind semantics can produce same-shape value differences.
These appear as `≈` in the comparison matrix.

Storage accounting measures `-storageDataPath`. Recorded gp3 capacity is
256 GiB for `M` and 1024 GiB for `L`. Those boards ran at the shared 12000 IOPS
and 1000 MB/s rate. Later boards use the size profile rate in
[FAIRNESS.md](../FAIRNESS.md#storage-devices).

## Running

```bash
BENCH_SYSTEMS=victoriametrics-single ./run.sh
```
