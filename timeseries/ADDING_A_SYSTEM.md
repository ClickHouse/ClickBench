# Adding a ClickBench timeseries system adapter

Each competing system is a directory `<system>/` with a `benchmark.sh` that
implements the adapter contract. See [FAIRNESS.md](FAIRNESS.md) for policy.

## Contract

### Environment (set by `run.sh`)

| Variable | Meaning |
|----------|---------|
| `BENCH_DATASET_DIR` | Dataset directory (`manifest.json` + framed remote-write file) |
| `BENCH_RUN_DATE` | Results date directory (`YYYYMMDD`), shared by all legs of a run |
| `BENCH_RESULTS_DIR` | Override for the results directory (default: `<system>/results/$BENCH_RUN_DATE`) |
| `BENCH_TIME_SHIFT_S` | Shared seconds added to sample + query timestamps |
| `BENCH_MACHINE` | Machine label for the results filename |
| `BENCH_GEN_WORKERS` | Frame-generation workers (default: half host CPUs) |
| `BENCH_LOAD_CONNECTIONS` | Parallel load connections (empty = adapter's tuned default) |
| `BENCH_KEEP` | `1` to keep adapter data dirs; on EC2, also stop the host instead of terminate |
| `BENCH_DATA_PARENT` | Parent for `bench_mktemp_data` (default `/var/tmp/timeseries`; EC2 mounts `/mnt/timeseries`) |
| `BENCH_QUERY_PHASE_BEGIN_HOOK` | Optional path to an executable file. The true-cold coordinator runs it after the first query's post-restart cache drop and immediately before that query's timed runs. Unset skips the hook. A non-file path, a non-executable path, or a nonzero exit fails the run |
| `BENCH_QUERY_PHASE_END_HOOK` | Optional path to an executable file. The true-cold coordinator runs it immediately after the last query's third run and before fragment merge. If the query loop fails after the query phase has started, the coordinator still runs this hook and then returns the original failure |
| `BENCH_TOPOLOGY_SYNC_HOOK` | Optional executable that syncs every data host in an external topology. The local `sync` command remains the default |
| `BENCH_TOPOLOGY_CACHE_SNAPSHOT_HOOK` | Optional executable that prints one JSON cache snapshot for every data host in an external topology. Local `/proc/meminfo` remains the default |
| `BENCH_TOPOLOGY_CACHE_DROP_HOOK` | Optional executable that drops source-data caches on every data host in an external topology. The local cache drop remains the default |

The system runs as a native binary with the whole machine and its own server
defaults: no container layers, no CPU or memory caps, no thread tuning. Pin
an exact release version and fetch it with `bench_fetch_file`,
`bench_fetch_tarball_binary`, or (for systems that ship as a whole
distribution tree) `bench_fetch_tarball_tree` from `lib/bench_common.sh`
(cached under `.bin/`).

### Lifecycle

1. Refuse to start if another bench server is still listening on a known
   port (`bench_assert_no_peers` from `lib/bench_common.sh`).
2. Start only this system: a pinned native release binary (or the local CH
   binary), backgrounded, with data under a run-local dir from
   `bench_mktemp_data` in `lib/bench_common.sh`.
3. Load via parallel Prometheus remote-write to the system's own receiver
   using `bench_loader` (the Go loader in `loadgen/`) with
   `BENCH_TIME_SHIFT_S`, `--connections`, and `--remote-write-version`.
   Pass version `2` only when the receiver advertises Remote Write 2.0.
   The loader writes a timestamped
   progress line to stderr at every 5% ingest milestone.
4. Settle fully: force (or wait for) all background merging/compaction to
   finish according to [FAIRNESS.md](FAIRNESS.md), honoring
   `BENCH_SETTLE=0` as an opt-out and recording strategy/wait/cap in the
   JSON `settle` block; then measure on-disk size and document accounting
   in JSON and in the adapter README. Settle logs use `bench_log_settle`.
   Report a percentage only when the adapter has measurable completed and
   total work. Otherwise, report `progress=unknown` with the current state.
   Use `stage_progress` when only one settle stage has measurable progress.
5. Run the shared true-cold coordinator from `lib/bench_common.sh`. The adapter
   supplies stop and start functions for the full process topology. An already
   exited process counts as stopped: call `bench_note_topology_death` and
   continue. The count is `processes_dead_before_stop`. Start must bring the
   topology back over settled data and return only after health checks pass.
   The coordinator runs `sync` and drops host caches while stopped, repeats
   both after restart, then runs each query three times. The query runner
   writes a timestamped completion line to stderr after each logical query.
6. Write `<system>/results/<size>/<YYYYMMDD>/<machine>.json` (use
   `bench_results_dir <system>` and `bench_run_date_iso` from
   `lib/bench_common.sh`; `bench_results_dir` inserts the size segment from
   `BENCH_SIZE`/`BENCH_SCALE`) and print the standard lines:
   `Load time: …`, `Data size: …`, `[r1, r2, r3],` per query. Result files
   are tracked in git; one file per (system, size, run date, machine).
7. Tear down on EXIT (`trap cleanup EXIT`); kill the server process, no
   leftover temp dirs. The orchestrator waits for full exit before the next
   system.

### Results JSON (required fields)

```json
{
  "backend": "<system>",
  "date": "<YYYY-MM-DD run date>",
  "version": "<binary version>",
  "binary_source": "<release download URL or binary resolution>",
  "machine": "<hostname>",
  "scale": 1,
  "scale_size": "S",
  "days": 0.0415,
  "total_samples": 1466880,
  "load_time_s": 1.23,
  "samples_per_sec": 1190000,
  "data_size_bytes": 9000000,
  "data_size_detail": { "note": "…" },
  "storage_accounting": "prom_live_tsdb_dir",
  "time_shift_s": 123456,
  "query_posture": {
    "name": "true-cold",
    "expected_queries": 40,
    "completed_queries": 40,
    "runs_per_query": 3
  },
  "query_lifecycle": [
    {
      "index": 1,
      "query": "r01_select_pod_info",
      "topology_stop_success": true,
      "processes_dead_before_stop": 0,
      "cache_drop_success": true,
      "stopped_cache_drop_success": true,
      "post_restart_cache_drop_success": true,
      "restart_success": true,
      "restart_duration_ms": 1234,
      "stopped_cache_before": {},
      "stopped_cache_after": {},
      "post_restart_cache_before": {},
      "post_restart_cache_after": {}
    }
  ],
  "queries": [ { "name": "…", "latencies": […], "min_latency": …, "data": …, "error": null } ]
}
```

Every string of a result is published on the website and must be plain text:
`validate-results.py` at the root of the repository refuses control characters,
`<`, `>` and the backslash. The error messages of the queries (`error`,
`run_errors[].error`) are the exception: they keep the raw text of the backend.

The shared coordinator labels a result `true-cold` only after it merges exactly
40 one-query fragments with 40 successful lifecycle records in suite order.
Passwordless `sudo` access to write `3` to `/proc/sys/vm/drop_caches` is a
recorded-run prerequisite. When a query-phase hook env var is set,
`query_posture.query_phase_hooks` records that hook's executable path, exit
code, and the query index at which it ran. The hooks are generic executables;
the result does not assign them storage-device meaning.

Recorded single-host runs use a gp3 volume provisioned from
`sizes/<size>/config.json`, at the advertised EBS maximum of that size's
instance type. See [FAIRNESS.md](FAIRNESS.md#storage-devices) for the table.
Document the required capacity by size in the adapter README, for peak use
during load and settle, not only the settled footprint. When a new adapter
needs more capacity than the size profile provisions, raise `volume_gib` in the
same change.

`scale` is the numeric cardinality scale. `scale_size` is its profile name
(`S`/`M`/`L`/`XL`/`XXL`) or `null` for a non-profile integer scale. Read both
from the dataset `manifest.json`.

Use a stable `storage_accounting` value that identifies the bytes measured.
Define the paths, APIs, included data, and excluded data in the adapter README.

### Allowed APIs

- Ingest: an online HTTP write API served by the system's own server.
  Remote-write is the shared protocol. A product may instead use its native
  online bulk API, and that path is a separate leaderboard entry. Offline
  block construction and file side-loading that bypass the server are not
  allowed.
- Query: `/api/v1/query` and `/api/v1/query_range` only

## Checklist

- [ ] Pinned release version or binary path documented in `<system>/README.md` (or adapter header)
- [ ] No resource caps or thread tuning (server defaults only)
- [ ] Shared time-shift honored
- [ ] Cleanup trap kills the server process and removes temp data
- [ ] Reusable lifecycle functions stop and restart the complete topology
- [ ] Every restart updates all PID variables used by the cleanup trap
- [ ] True-cold lifecycle fails on stop, cache-drop, restart, or health failure
- [ ] The stop function treats an already-exited process as stopped and notes it
- [ ] `storage_accounting` set and measurement explained in `data_size_detail`
- [ ] Does not leave processes that would trip the next adapter's guard
- [ ] Smoke: `BENCH_SYSTEMS=<system> ./run.sh` completes alone

## One system at a time

`run.sh` runs adapters one at a time so each gets the whole machine. Do not
background `benchmark.sh` or add a parallel mode. See
[FAIRNESS.md](FAIRNESS.md).
