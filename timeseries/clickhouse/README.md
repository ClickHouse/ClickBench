# ClickHouse adapter

The recorded run boots one dedicated server on its own machine.

Binary: `.bin/clickhouse` if present, else `clickhouse` on PATH. Fetch the
current master binary from `https://builds.clickhouse.com/master/aarch64/clickhouse`
on aarch64. Use `https://builds.clickhouse.com/master/amd64/clickhouse` on
x86_64. Or point `BENCH_CH_BINARY` at a local build with TimeSeries support.

- Write: remote-write receiver on the main HTTP port (`prometheus_api_v1` at
  `/prometheus/api/v1/write`), Remote Write 1.0. Series-sharded parallel connections; default
  all host cores (override with `BENCH_LOAD_CONNECTIONS`). Each request
  contains eight source frames by default (override with `BENCH_FRAMES_PER_REQUEST`).
  Each request is decoded and inserted on its own handler thread, so parallel
  connections spread the per-request protobuf decode and insert work across cores
- Query: main HTTP `prometheus_api_v1` at `/prometheus/api/v1`
- Table: `default.bench` (`ENGINE = TimeSeries`)
- Users: `allow_experimental_time_series_table=1`, `allow_experimental_time_series_aggregate_functions=1`, and `time_series_prefer_recent_samples_table=1`
- Threads / memory / caches: server defaults (no tuning)
- Storage accounting: `ch_parts_bytes` (`system.parts` bytes_on_disk)

## Fairness notes

This entry uses the Prometheus remote-write receiver.

Settle first waits for `system.merges` to become empty. It then runs
`OPTIMIZE TABLE ... FINAL SETTINGS optimize_throw_if_noop=1` on each non-empty
TimeSeries inner table, waits for merges again, and requires one active part
per inner table. It then waits until `system.parts` has no inactive parts.
`BENCH_CH_INACTIVE_PARTS_MAX_S` limits this wait and defaults to 1800 seconds.
The result records the wait in `settle.wait_s` and a reached limit in
`settle.capped`. `old_parts_lifetime` is 0, so the server removes merged parts
without the default delay and a restart does not load them again.

The true-cold lifecycle restarts the ClickHouse server before each query. The
query cache is not enabled. `use_uncompressed_cache` remains at the server
default. `async_load_databases` is false and `primary_key_lazy_load` is 0 so
table and primary-key metadata load during restart. See
[FAIRNESS.md](../FAIRNESS.md#eager-metadata-load-at-startup). Returned values
are compared with Prometheus.

Storage accounting uses active TimeSeries inner-table parts from
`system.parts`. Recorded gp3 capacity is 512 GiB for `M` because
`OPTIMIZE FINAL` needs temporary merge space. It is 1024 GiB for `L`. Both
boards ran at the shared 12000 IOPS and 1000 MB/s rate. Later boards use the
size profile rate in [FAIRNESS.md](../FAIRNESS.md#storage-devices).

## Running

```bash
BENCH_SYSTEMS=clickhouse ./run.sh
```
