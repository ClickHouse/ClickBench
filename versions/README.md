# ClickHouse Versions Benchmark

This benchmark runs the **same** workload on the **same** data across every
historical and current ClickHouse version, to show how performance has evolved
over the years. It is published at https://benchmark.clickhouse.com/versions/
and described in the blog post
[ClickHouse Over the Years with Benchmarks](https://clickhouse.com/blog/clickhouse-over-the-years-with-benchmarks).

Please don't confuse it with the per-commit ClickHouse Performance Test, described
[here](https://clickhouse.com/blog/testing-the-performance-of-click-house).

## How it works

Every ClickHouse release is published as a Docker image, so each version is run
in its own container — from `1.1.54xxx` (2018) to today — with no host install.

1. **`list-versions.sh`** — selects the versions to test and resolves an image
   for each. Rules: keep **all** of the `1.1.x` family; for calendar-versioned
   releases (18.x+) keep only the **latest patch within each major.minor**.
   Historical images come from `yandex/clickhouse-server`; modern ones from
   `clickhouse/clickhouse-server`. A version with no image falls back to
   installing the `.deb`/`.tgz` from packages.clickhouse.com into Ubuntu.

2. **`prepare-data/prepare.sh`** — prepares the canonical data files once, in the
   **Native** format, using only the oldest-compatible types so a single set of
   files loads into *every* version (validated against `1.1.54378`):
   - `hits.native` — ClickBench `hits` (100M rows, 105 columns).
   - `ssb.native` — Star Schema Benchmark `lineorder_flat` (scale factor 100).
   - `mgbench{1,2,3}.native` — Brown benchmark `logs1`/`logs2`/`logs3`.
   - `tpch_*.native` — TPC-H, 8 tables from the `dbgen` generator at scale
     factor 40 (~10 GB compressed).
   - `tpcds_*.native` — TPC-DS, downloads the 24 published Native files at scale
     factor 32 (~10 GB compressed).
   - `coffeeshop_*.native` — Coffee Shop benchmark (`fact_sales` + `dim_locations`
     + `dim_products`), from the published Iceberg tables; the smallest fact
     table (`fact_sales_500m`, 500M rows) is used, minus the unused
     high-cardinality `order_line_id` column.
   - `ontime.native` — airline on-time performance (single table), from the saved
     copy in the public bucket, narrowed to the 12 columns its queries use.
   - `uk_price_paid.native` — UK land registry "price paid" (single table, ~28M
     rows / ~200 MB), preprocessed per the ClickHouse docs.
   - `job_*.native` — Join Order Benchmark, 21 tables (a snapshot of IMDB) from
     the canonical CSV dump.
   - `taxi.native` — NYC `trips` (narrowed to the 5 columns its queries use).
   - `bluesky/file_*.json.gz` — [JSONBench](../json/): the Bluesky dataset, 100
     files of a million JSON documents each, downloaded as is (not converted to
     Native). They load whole into a `JSON` column (`INSERT ... FORMAT
     JSONAsObject`, one INSERT per file as in JSONBench, skipping the few documents
     that are not valid JSON). A single INSERT of all 100 files runs out of memory
     on 26.8 and 26.9 (memory accumulates over one long INSERT there).

   Type downgrades: `LowCardinality`→`String`, `IPv4`→`String`,
   `DateTime64`→`DateTime`, enums→`String`, TPC-H/TPC-DS `Decimal`→`Float64`
   (TPC-H `CHAR(N)`→`FixedString(N)`; TPC-DS NULLs → type defaults so its
   non-Nullable columns load); `Nullable` is kept only where the query set needs
   `IS NULL` (mgbench `logs1`). Tables without a natural date carry a synthesised
   `Date` column (`log_date` / TPC-H dimensions' constant `synth_date`) so the
   legacy `MergeTree` engine works.

3. **`create/create.sh <version> <dataset> <table>`** — emits version-appropriate
   DDL. Modern releases use `ENGINE = MergeTree PARTITION BY … ORDER BY …`; the
   earliest `1.1.x` (before custom partitioning, < `1.1.54310`) use the legacy
   positional `ENGINE = MergeTree(date, (key), 8192)`. Column lists live in
   `create/schema/*.columns` (dataset-qualified, e.g. `tpcds_customer.columns`,
   where a table name is shared across datasets). The JSONBench table `bluesky`
   is written out in `create.sh` itself: a `JSON` column with the typed paths of
   JSONBench, sorted by them from 24.12 (earlier versions reject a JSON subcolumn
   in `ORDER BY`, so 24.8 .. 24.11 get `ORDER BY tuple()`); before 25.3 the
   runner creates it with `allow_experimental_json_type`.

4. **`run-version.sh <version> [image]`** — starts the server, creates each
   dataset's tables **in its own database** (so same-named tables like TPC-H and
   TPC-DS `customer` don't collide), loads each Native file with the simplest
   possible `clickhouse-client INSERT … FORMAT Native`, then times every query in
   `queries/{mgbench,ssb,hits,tpch,tpcds,coffeeshop,taxi,...,jsonbench}.sql` (`TRIES` runs each,
   dropping the page cache between queries) and writes `results/<version>.json`.
   A query gets `QUERY_TIMEOUT` seconds (default 100) and records `null` past that.
   The client's timeout does not end the query on the server, so the runner then
   takes it off: `KILL QUERY`, and if a query still runs `QUERY_KILL_TIMEOUT`
   seconds later (default 60), or the version cannot list its queries, the server is
   killed and started again. No query is timed next to one that was given up.

5. **`run-all.sh`** — runs `run-version.sh` for every selected version.

6. **`generate-results.sh`** — folds `results/*.json` into `index.html`.

## NULL handling in JOB, TPC-H and Coffee Shop

Through 26.12, these datasets keep their historical schemas and queries.
From 27.1 and on `master`, the runner uses the same Native files with these changes.

- JOB loads empty `note` strings as NULL in all six tables with that column.
  The files cannot distinguish missing notes from genuinely empty strings.
  Previously, nine `IS NULL` queries could finish without reading any rows.
- TPC-H uses `join_use_nulls=1` so Q13 counts zero qualifying orders for
  customers without a match in the left join.
- Coffee Shop Q15 passes NULL as the default to `lagInFrame` so the first
  quarter in each partition has no previous profit.

## TPC-DS schema change

All versions read the same Native files. Through 26.12, the runner uses the
historical `Float64` schema and substitutes integer zeros for Q5's decimal
zeros so the `UNION ALL` has a common numeric type.

From 27.1 and on `master`, the tables follow [ClickHouse's TPC-DS schema](https://github.com/ClickHouse/ClickHouse/blob/master/tests/benchmarks/tpc-ds/init.sql)
with `Date32` for dates. During `INSERT ... FORMAT Native`, ClickHouse skips
`synth_date` and rounds amounts to cents before storing them as decimals.
The input files already replaced NULLs with defaults and narrowed dates to
`Date`. The new schema cannot recover those original values. Queries use the
[TPC-DS settings](https://github.com/ClickHouse/ClickHouse/blob/master/tests/benchmarks/tpc-ds/settings.json)
and Q5 runs unchanged. Load times, sizes and query timings across this boundary
also reflect the schema change.

## Usage

```bash
# 1. Prepare the data once (full scale — reproduces the original benchmark).
#    For a quick smoke test use a slice:
#      HITS_PARTS=0 SSB_SCALE=1 TAXI_GLOB=trips_xaa.csv.gz ./prepare-data/prepare.sh
./prepare-data/prepare.sh

# 2. Benchmark one version, a few, or all of them.
./run-version.sh 1.1.54378
./run-all.sh 1.1.54378 19.6.3.18 24.8.1.1
./run-all.sh                      # every version from list-versions.sh

# 3. Regenerate the website.
./generate-results.sh
```

Requires Docker and a recent `clickhouse` binary (used only for data prep;
install with `curl https://clickhouse.com/ | sh`).

### Runtime and scale

At the original-blog scale, a single version takes on the order of **hours**
(measured ~4h on `1.1.54019`), dominated by loading the ~1.3B-row taxi table and
the cold first run of each query. The full ~143-version sweep is therefore a
**multi-week** job. To make it tractable, dial down the dominant dataset at prep
time, e.g. a ~100M-row taxi slice:

```bash
TAXI_GLOB='trips_xa[a-n].csv.gz' ./prepare-data/taxi.sh   # ~14 of 175 files
```

Smaller `HITS_PARTS` / `SSB_SCALE` reduce the others similarly. The runner is
unchanged — only the prepared file sizes differ.

## Running in the cloud (unattended)

Like the main ClickBench, each version can be benchmarked on its own fresh VM
that self-terminates and sends its result to the sink:

```bash
./run-benchmark.sh 1.1.54378            # one version on a c7a.4xlarge
machine=c6a.metal ./run-benchmark.sh 24.8.1.1
datasets="hits ssb" ./run-benchmark.sh 25.1.1.1   # subset of datasets
./run-all-benchmarks.sh                 # one VM per runnable version
```

`run-benchmark.sh` resolves the version's image via `list-versions.sh`, renders
`cloud-init.sh.in`, and starts an EC2 instance (terminate-on-shutdown, capacity
retry). The VM installs Docker, downloads the prepared Native files from
`s3://clickhouse-public-datasets/versions-benchmark/*.native.zst`, builds the
image from source if the version has none (`clickhouse-built:*`, using the tag +
GCC from `build-from-source/versions.txt`), runs `run-version.sh`, and POSTs the
result JSON (enriched with the machine type, `kind:"versions-benchmark"`) plus
the log to `sink.data` on play.clickhouse.com. Unlike the main benchmark, there
is no materialized view here: the whole result is one row of `sink.data`, and
`fetch-results.sh` reads it back out of those rows (see below).

The same thing on demand from GitHub: the **Run the versions benchmark**
workflow (`.github/workflows/versions-benchmark.yml`, `workflow_dispatch`) takes
the versions (exact, a prefix, or `master`), the machine types, and optionally
the datasets / tries / timeout / repository / branch, and launches one machine
per (version, machine type) with `run-benchmark.sh`. Its defaults for the
repository and branch are the ones the workflow was dispatched from, so a branch
can be tested without merging it first.

Notes: all datasets run by default (`datasets="hits ssb mgbench tpch tpcds
coffeeshop ontime uk job taxi jsonbench"`; the versions before 24.8, which have no
`JSON` type, don't download jsonbench); the taxi table is narrowed to the five columns its queries
use (~15 GB), so it no longer dominates. Pass a subset via `datasets=` to skip
some. While this branch is unmerged, pass `branch=versions-benchmark-rework`.
Missing dataset files in the bucket are skipped (their queries report null).

## Collecting the results

`fetch-results.sh` reads the results back from the sink — for each version the
latest complete run (`argMax(content, time)` over the `kind: versions-benchmark`
rows) — adds the release date, drops incomplete loads, and writes
`results/<version>.json`; `apply-minvers.py` then normalises every file to the
current `queries/*.minver`. The committed result files are produced solely by
this script; don't edit them by hand.

```bash
CONNECTION_PARAMS='--user clickbench --password *** --host play.clickhouse.com --secure' \
    ./fetch-results.sh              # every version; rebuilds results/ from scratch
SINCE_HOURS=24 ... ./fetch-results.sh   # only what arrived in the last 24 hours
./generate-results.sh               # rebuild data.generated.js for the page
```

This runs by itself: the **Collect versions benchmark results** workflow
(`.github/workflows/versions-collect-results.yml`) calls
`collect-new-results.sh` every hour, which fetches the last day's results,
rebuilds `data.generated.js` when they changed, and commits both as an
automated, auto-merged pull request (branch `auto-results/versions`). Runs that
sent a log but no complete result — still running, crashed, or an incomplete
load — are listed in the job summary. Dispatch it manually with `full: true` to
refetch every version (it refuses to publish if that loses more than a tenth of
the result files, which would mean a broken query rather than lost results).

## Query set

349 queries in a fixed order: mgbench (15) + Star Schema Benchmark (13) +
ClickBench/hits (43) + TPC-H (22) + TPC-DS (103) + Coffee Shop (17) + ontime (11)
+ UK price-paid (3) + Join Order Benchmark (113) + taxi (4) + JSONBench (5). See `queries/*.sql`.
A new dataset is appended at the end of the order, so the results of earlier runs
stay valid: `apply-minvers.py` pads them with nulls for its queries (the runs made
before JSONBench was added have 344 results).
JSONBench's queries are the ones of the ClickHouse entry of [JSONBench](../json/clickhouse/queries.sql).
The TPC-H, TPC-DS and JOB queries are the official sets taken
from the ClickHouse repository (`tests/benchmarks/tpc-{h,ds}/queries`), flattened
to one line each (TPC-H Q15 is rewritten from its `CREATE VIEW` form into a single
`WITH` query; TPC-DS two-part queries become two lines, giving 103 statements from
the 99 queries). Their many joins, subqueries and window functions only run on
modern versions — older releases report `null`. Results are reported one row per
query, with `null` for queries a given version cannot run.

The previous apt-based scripts are kept under `scripts/` and `unified_scripts/`
for reference.

## Old-version repair

Two fixes let the benchmark reach back to the very first published image
(`1.1.54019`, Sept 2016):

- **IPv4 listen override** (`config/listen.xml`, mounted into every image):
  old images default to `<listen_host>::</listen_host>` (IPv6) and crash on
  boot when the host has IPv6 disabled.
- **Sidecar client**: the oldest server images ship only `clickhouse-server`,
  no client binary. The runner detects this and drives them with the
  matching-version `yandex/clickhouse-client:<v>` image as a sidecar sharing
  the server's network namespace — same native protocol, precise `--time`.

With these, `1.1.54019` runs 62 of the 75 queries; the 13 nulls are genuine
era limitations (e.g. `Nullable`, which mgbench `logs1`/`logs3` need, postdates
that build; likewise a few `toYYYYMM` / `replaceOne` / `COUNT(DISTINCT)` cases).

### Building the never-published versions from source

The earliest releases — the bare-number tags `53973`..`54011` and a few `1.1.x`
that were never pushed as an image or package (`1.1.54165`, `54318`, `54335`,
`54336`, `54358`, `54362`, `54370`) — are resurrected by compiling them from
source in their contemporary environment (`build-from-source/`):

```bash
cd build-from-source
./build.sh 1.1.54165 v1.1.54165-stable   # one version -> clickhouse-built:1.1.54165
./build-all.sh                            # everything in versions.txt
```

`Dockerfile.ubuntu1604` pins the era toolchain (Ubuntu 16.04) and builds each
tag in a contemporary environment, packaging a runnable image
(`clickhouse-built:<v>`) with IPv4 listening, a `clickhouse` multi-call shim,
and the pre-created data dirs the 2016 server needs. `build-all.sh` runs several
builds concurrently (`JOBS`, default 6) since a single `make -j$(nproc)` doesn't
saturate the cores on these small codebases. `list-versions.sh` routes these
versions to their `clickhouse-built:<v>` image automatically.

What it took to make the old tree build on a modern host (encoded in the
Dockerfile and `versions.txt`):
- **Compiler escalates by era** — the required GCC is recorded per version in
  `versions.txt` (4th column): gcc-5 for the 2016 tags, gcc-6 for `1.1.54318`,
  gcc-7 for `1.1.54335`+ (pulled from the `ubuntu-toolchain-r` PPA via `ARG GCC`).
- **Strip `-Werror`** from the project's cmake (the tree hardcodes it and leaks
  clang-only `-Wno-*` flags into the GCC build).
- **Submodules** — the 2016 tags vendor contrib (none); the later `1.1.x` use
  submodules, one of which (`contrib/zookeeper`) points at a now-deleted repo, so
  we init submodules tolerantly and let cmake fall back to system
  `libzookeeper-mt-dev`.
- The slow apt layer is keyed only on the GCC version, so it is cached and shared
  across all builds of the same compiler.

## Notes and limitations

- The 8 oldest builds (`1.1.54011`, `54165`, `54318`, `54335`, `54336`,
  `54358`, `54362`, `54370`) were never published as an image or package, so
  `list-versions.sh` lists them with the marker `unavailable` and the sweep
  skips them. Everything from `1.1.54019` on is runnable.
- A version that fails to start, create a table, or load data is recorded as a
  failure / `null` rows rather than aborting the sweep.
- Native files are stored zstd-compressed (level 6) and streamed through
  `zstd -dc | clickhouse-client` at load time.
- Validated end-to-end on `1.1.54019` (oldest, via sidecar), `1.1.54378`
  (legacy baseline), `19.8.3.8` (mid), and a modern `24.8` release.
