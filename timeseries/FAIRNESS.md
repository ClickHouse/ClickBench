# Fairness policy

The timeseries benchmark compares online ingest and PromQL query behavior. This file defines
the rules shared by every adapter. Each adapter README records the
system-specific implementation.

## Common boundaries

- Ingest uses an online HTTP write API served by the system.
- Offline block construction and file side-loading are excluded.
- Query uses `/api/v1/query` and `/api/v1/query_range`.
- Every adapter receives the same deterministic dataset and timestamp shift.
- Each recorded single-host run uses a dedicated machine.
- Adapters run as native binaries with the whole machine and no CPU cap.

A native online ingest path can be measured when it represents a supported
product interface. A different ingest path gets a separate leaderboard entry.
Remote Write 1.0 and Remote Write 2.0 stay on the same adapter when the
receiver advertises both. The adapter README records the protocol default.

## Load timing and connections

`load_time_s` covers the interval from the first request start to the last
request completion. Frame generation runs concurrently and remains inside the
timed interval.

Series are sharded across parallel connections. Each series remains on one
connection with increasing timestamps. Adapters tune connection counts for
successful use of the host and record the count in `loader.connections`.

Transient HTTP 429 and 5xx responses are retried with backoff inside the timed
region. The additional time remains part of the result.

The loader writes UTC timestamps to stderr at every 5% ingest milestone.
These progress lines do not change the result JSON.

## Settled storage

Adapters settle background merges and compaction before storage measurement
and queries. Each result records the strategy, elapsed time, limit, and final
state under `settle`.

`BENCH_SETTLE=0` can skip this step for experiments. Such a run does not use
the standard settled-storage posture.

The adapter README defines the settle operation and completion checks.

Settle status lines include UTC timestamps. An adapter reports a percentage
only when the database exposes measurable completed and total work. Other
adapters report `progress=unknown` with their current merge, compaction, or
task state. A measurable part of a multi-stage settle uses `stage_progress`.

## Single-host query lifecycle

Each query runs three times. Before each query, the adapter:

1. Stops every process in its topology.
2. Runs `sync` and drops host caches.
3. Restarts the complete topology over settled data.
4. Waits for health checks.
5. Runs `sync` and drops host caches again.

Run one is cold. Warm latency is the lower latency from runs two and three.
The answer of every run is checked after its timer stops. A failed run has no
latency, and its query has an error.
A failed stop, cache drop, restart, or health check invalidates the run.
The query runner writes a UTC timestamp after each logical query completes.

Query result caches are disabled. Later runs measure recomputation with source
data available to the system and operating-system caches.

## Eager metadata load at startup

Adapters may load table, index, or block metadata during process start, before
the timed query. Product defaults that delay that work until the first query
move startup cost into query latency. The true-cold restart already waits for
health after start, so that work belongs in restart.

Query result caches stay off. Warming source-data caches is not part of this
exception.

## Query limits

Adapters can raise protective caps that reject an otherwise answerable query.
Examples include query timeouts, sample-count limits, and result-row
truncation limits. The cost then appears as latency instead of an artificial
refusal.

Adapters can raise a query worker cap when its default leaves the size
profile's CPUs unused. The adapter README records the value.

Adapters do not raise real-memory safety limits. A query that exceeds the
machine memory budget remains an error.

Request decomposition changes the query execution shape. An adapter that
splits one suite request into smaller requests gets a separate leaderboard
entry. `thanos-query-frontend` is separate from `thanos` for this reason.

## Results and returned values

Each result must include:

- ingest time and samples per second
- stored bytes and a named `storage_accounting` method
- query latencies and errors
- query posture and lifecycle records
- result shape and value fingerprints

Prometheus is the returned-value reference when present. Fingerprints compare
series count, point count, labels, timestamps, and values. Numeric values use
the tolerance:

```text
abs(a - b) <= eps + rel_eps * max(abs(a), abs(b))
```

The defaults are `eps=1e-6` and `rel_eps=1e-9`. Documented semantic
differences remain visible in the comparison output. Errors and missing
queries receive a penalty in the relative score.

See [RESULTS.md](RESULTS.md) for scoring and comparison output.

## Storage devices

Recorded single-host runs attach two gp3 volumes:

| Disk | Mapping | Size | IOPS / throughput |
| --- | --- | --- | --- |
| Root OS | `/dev/sda1` | 100 GiB | gp3 defaults (3000 / 125) |
| Adapter data | `/dev/sdf` | `volume_gib` from the size profile | profile `iops` / `throughput_mibps` |

The data volume is provisioned to the advertised EBS maximum of the size
profile's instance type. `sizes/<size>/config.json` holds `volume_gib`,
`iops`, and `throughput_mibps`. Every adapter on a board uses the same
provisioned rate, because every adapter of a size runs on that size's
machine. Result JSON `host.volume_gib` is the data disk.

| Size | Instance type | Data volume | IOPS | Throughput |
| --- | --- | --- | --- | --- |
| S | `m7g.xlarge` | 100 GiB | 40000 | 1250 MiB/s |
| M | `m7g.2xlarge` | 750 GiB | 40000 | 1250 MiB/s |
| L | `m7g.4xlarge` | 1536 GiB | 40000 | 1250 MiB/s |
| XL | `m7g.8xlarge` | 3072 GiB | 40000 | 1250 MiB/s |
| XXL | `m7g.16xlarge` | 6144 GiB | 80000 | 2000 MiB/s |

`m7g.16xlarge` advertises 2500 MB/s, above the gp3 per-volume ceiling of
2000 MiB/s, so XXL takes the ceiling.

Boards recorded before this table used 12000 IOPS and 1000 MB/s. Cold query
times from those boards are not comparable with later runs.

Capacity can differ because write amplification and settle operations differ.
The adapter README records the capacity that adapter needs by size. The size
profile provisions one data volume for the whole league, so `volume_gib`
covers the largest adapter at that size. Capacity must cover peak use during
load and settle.

### Shared data-volume filesystem

Every adapter uses the same format and mount. There is no per-adapter
filesystem or mount option.

- Filesystem: ext4
- Mount: `UUID=<uuid> /mnt/timeseries ext4 defaults,noatime 0 2`
- Barriers and default journaling stay on. Do not use `nobarrier` or
  `data=writeback`.
- Do not use the `discard` mount option.
- Discover the disk as the non-root block device, then persist by UUID.
- At `volume_gib >= 1024`, format with
  `mkfs.ext4 -F -O 64bit,huge_file,extent -T huge`. Below that,
  `mkfs.ext4 -F`. This rule is by disk size, not by adapter.
- If the disk already has a filesystem (stop/start), mount it. Do not
  format again.

Root stays the Ubuntu AMI filesystem. Do not remount root with bench options.

When `keep=1` / `BENCH_KEEP=1`, adapters keep their data directory, the data
volume has `DeleteOnTermination=false`, and the instance stops on shutdown
instead of terminating. Both volumes stay attached. When `keep=0`, the
instance terminates and both volumes delete with it.

## Adapter notes

- [Prometheus](prometheus/#fairness-notes)
- [ClickHouse](clickhouse/#fairness-notes)
- [Mimir](mimir/#fairness-notes)
- [Cortex](cortex/#fairness-notes)
- [VictoriaMetrics single-node](victoriametrics-single/#fairness-notes)
- [VictoriaMetrics cluster](victoriametrics-cluster/#fairness-notes)
- [Elasticsearch](elasticsearch/#fairness-notes)
- [Thanos](thanos/#fairness-notes)
- [Thanos with query frontend](thanos-query-frontend/#fairness-notes)
