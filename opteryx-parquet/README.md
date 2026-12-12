# Opteryx

Opteryx is an in-process SQL query engine. Query **planning** (parse, bind,
optimize) runs in Python; query **execution** is native (Cython/C++). It
queries Parquet directly from storage with no preloading or preprocessing,
which makes it well suited to ad hoc analytics.

For more information, visit:

- [Opteryx Documentation](https://docs.opteryx.app/)
- [Opteryx GitHub Repository](https://github.com/mabel-dev/opteryx-core)

This page benchmarks Opteryx (PyPI package `opteryx-core`) on data written by
its own Parquet writer. The load step rewrites ClickBench's split Parquet files
with Opteryx's writer (rugo), using the writer's default settings; queries then
run against the rewritten files. The data stays Parquet (converted on load, the
conversion counted as load time).

Its counterpart is `Opteryx (Parquet, partitioned)` in `../opteryx`, which reads
the provided files as shipped.

### Load step

`load` runs `convert.py`, which reads each `hits_N.parquet` and writes it back
with `rugo.parquet.write_parquet` (one output file per input file, row counts
checked against the source). The codec, rows per row group and row groups per
block are set at the top of `load`. Only the files the writer produces are kept,
so `data-size` measures the rewritten dataset. Nothing is precomputed: the
rewrite changes layout, encoding and declared types, not values.

The provided files carry no logical types, so the load gives the time columns
theirs — the same retyping the loading entries do in their `CREATE TABLE`:
`EventTime`, `ClientEventTime` and `LocalEventTime` (integer epoch seconds) are
written as `TIMESTAMP`, and `EventDate` (an integer day count) as `DATE`. Every
other column is written with the type it was read as.

Each file's rows are written sorted by the primary key (`CounterID, EventDate,
UserID, EventTime, WatchID`), the clustered primary key the rules allow. 92 of
the 100 provided files are already in that order; the other eight
(`hits_57/68/80/90/92/94/96/98`) are each two sorted runs, which the sort
merges. Rows never move between files.

A worker holds a whole decoded, sorted file (up to ~8 GB for the largest), so
`convert.py` runs up to one worker per core but starts a file only when its
estimated peak fits in a memory budget of 70% of `MemAvailable`, largest files
first; a file too big for the budget runs on its own.

### Process model

Opteryx is an in-process engine, and this entry runs it the way it is deployed:
as a long-lived service. `start` launches `server.py`, a standard-library HTTP
wrapper that imports `opteryx` and waits; `query` posts each statement to it.
This is the same shape as the pandas/polars entries.

- `BENCH_RESTARTABLE=yes`: the driver stops the server, drops the OS page cache
  and starts a fresh process before every query, so try 1 is cold. Tries 2-3
  run in the same process.
- `BENCH_DURABLE=yes`: the data is Parquet on disk and nothing is loaded into
  process memory.
- `start` launches the service and nothing else: no warm-up query, and the
  dataset is not touched. `check` reads `/health` and runs no query.
- There is no query-result cache. What carries from try 1 to tries 2-3 is
  process state: imported modules and the engine's Parquet footer and schema
  caches.
- The reported time is the server-side drain of `execute_to_morsels`, the same
  span the previous process-per-query entry measured. Rendering the result as
  TSV happens after the clock stops.

---

## Generating Benchmark Results

### High-level Steps
1. Set up the environment.
2. Install Python and the required dependencies.
3. Download the benchmark dataset.
4. Rewrite it with Opteryx's writer (this is the load step).
5. Run the benchmark script.

### Detailed Instructions

1. **Start an AWS EC2 instance**
   - OS: Ubuntu 24
   - Architecture: 64-bit (x86_64 or AArch64)
   - Instance Type: `c6a.4xlarge`
   - Root Storage: 500 GB gp2 SSD
   - Advanced Details: ensure 'EBS-optimized instance' is **disabled**.

2. **SSH into the instance** (after status checks complete):
   ~~~bash
   ssh ubuntu@{ip}
   ~~~

3. **Update the package list and install Git**
   ~~~bash
   sudo apt-get update -y
   sudo apt-get install git -y
   ~~~

4. **Clone the ClickBench repository**
   ~~~bash
   git clone https://github.com/ClickHouse/ClickBench
   cd ClickBench/opteryx-parquet
   ~~~

5. **Run the benchmark script**
   ~~~bash
   sudo ./benchmark.sh
   ~~~

### Python version

`opteryx-core` publishes cp314 x86_64 and AArch64 manylinux wheels and declares
no runtime dependencies, so `install` is a single binary-wheel download with no
on-box compilation and no toolchain.

`install` pins the release (`opteryx-core==0.10.15`, the latest release on
2026-12-12; PyPI keeps only the recent releases, and `0.9.175`, pinned when
this entry was drafted, is no longer there) and fails if the imported
version differs, so a published result names the build that produced it.

### Query dialect

`queries.sql` adapts queries to Opteryx's dialect. The adaptations are syntactic
— they do not change what is computed, the rows returned, or the work the engine has to do:

- **Q43** — `TRUNC(<ts>, 'minute')` rather than `DATE_TRUNC('minute', <ts>)`.
- **Q29** — the `REGEXP_REPLACE` pattern and replacement use `b''` and `r''`
  literals so the backslash reference survives to the regex engine.
- **Q37-Q43** — the date literals are typed (`EventDate >= '2013-07-01'::DATE`):
  Opteryx does not compare a `DATE` with a string.

`EventTime` and `EventDate` are typed by the load step, so no query casts a
column.

### Hardware coverage

The results submitted with this entry are from `c6a.4xlarge`, the canonical
machine. Results for the other instance types in the ClickBench fleet come from
the ClickBench benchmark runs, not from submitted measurements.

### Known Issues

- On the memory-constrained instances the state of the heaviest `GROUP BY` and
  `ORDER BY` queries does not fit in the memory budget of a query. On
  `opteryx-core` 0.10 such a query fails unless a spill store is set (Q19, Q33,
  Q34 and Q35 on the 16 GB of `c6a.2xlarge`, more on the smaller machines), so
  `./start` sets `KVSTORE_LOCATION` to a directory of the entry, as
  `opteryx-iceberg` does, and the state spills there. Its contents are scoped
  to one query and discarded when it ends. With `0.9.175`, pinned before, these
  queries went into the 16 GB swapfile that ClickBench's `cloud-init`
  configures for every system, and completed two orders of magnitude slower.
