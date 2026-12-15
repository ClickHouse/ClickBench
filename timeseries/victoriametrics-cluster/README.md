# VictoriaMetrics cluster adapter

Pinned release: `victoria-metrics-cluster 1.149.0`, native linux binary for the host architecture
cluster binaries (override with `BENCH_VM_VERSION`).

- Mode: single-host cluster (1 `vmstorage` + 1 `vminsert` + 1 `vmselect`)
- Write: `POST /insert/0/prometheus/api/v1/write` on vminsert; series-sharded
  parallel connections; default all host cores (override with
  `BENCH_LOAD_CONNECTIONS`)
- Query: `/select/0/prometheus/api/v1/query[_range]` on vmselect
- Storage accounting: `vm_data_dir` (`du` of vmstorage `-storageDataPath`)
- Resources: whole machine, server defaults (no caps)
- Replication: default factor 1 (one storage node)

Leaderboard entry: `victoriametrics-cluster`. The single-node topology is a
separate entry under `victoriametrics-single/`.

After load, the adapter calls `/internal/force_flush` and
`/internal/force_merge` on `vmstorage` (`vmselect` has no merge APIs), then
waits for merges to finish. The completion checks are under
[Fairness notes](#fairness-notes).

vmselect flags mirror the single-node query guards: `-search.latencyOffset=0s`,
`-search.maxSamplesPerQuery` defaults to `5000000000` for S/M/L and
`20000000000` for XL, then `500000000000` for XXL (override
`BENCH_VM_MAX_SAMPLES_PER_QUERY`). For XXL,
`-search.maxWorkersPerQuery=64` replaces the default limit of 32 and matches
the profile's 64 vCPUs. `-search.maxQueryDuration=30m` sets the query timeout.
vminsert uses `-maxInsertRequestSize=134217728` for the same frame-size reason
as single-node. MetricsQL `rate()` semantics still differ from PromQL; those show
as `≈` in the compare matrix.

## Fairness notes

Settle calls `/internal/force_flush`, then `/internal/force_merge` on
`vmstorage`. After a 30-second scheduling grace, the adapter requires
`vm_active_force_merges == 0` and `vm_active_merges == 0` on two consecutive
polls. `BENCH_VM_SETTLE_MAX_S` defaults to 14400 seconds.

The single-host true-cold lifecycle restarts `vmstorage`, `vminsert`, and
`vmselect` before each query. `-search.disableCache` on `vmselect` disables
the query result cache.

`-search.latencyOffset=0s` aligns range points with Prometheus. MetricsQL
`rate` and lookbehind semantics can produce same-shape value differences.
These appear as `≈` in the comparison matrix.

Storage accounting measures the `vmstorage` data path. Recorded gp3 capacity
is 256 GiB for `M` and 1024 GiB for `L`. Those boards ran at the shared
12000 IOPS and 1000 MB/s rate. Later boards use the size profile rate in
[FAIRNESS.md](../FAIRNESS.md#storage-devices).

## Running

```bash
BENCH_SYSTEMS=victoriametrics-cluster ./run.sh
```
