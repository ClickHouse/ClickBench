# zhdb ClickBench entry

This directory is the ClickBench system entry for **zhdb**. It follows the
upstream layout (`benchmark.sh`, `install`, `load`, `start`, `stop`, `check`,
`query`, `data-size`, `create.sql`, `queries.sql`, `schema.tsv`,
`template.json`, `results/`) so the shared `lib/benchmark-common.sh` driver can
run it unmodified.

Status: **100M × 105-column run complete on c8g.4xlarge (PR #55).** The
streaming loader keeps the load within 30 GiB, and the server projects the 25
columns referenced by the 43 queries. The 25-column four-way comparison below
is the same-machine load/hot reference against DuckDB 2.1, pgrust and Umbra.

## Verified today (development projection, 25 columns)

On the official `c8g.4xlarge` machine class (16 vCPU, 30 GiB, EBS gp3), with
the first 25 columns of the official 100M hits dataset (the columns referenced
by the 43 queries):

```
rows:      99,997,497
load:      96.4 s (out-of-core loader)
snapshot:  4,407,947,749 B
hot:       3,511-3,522 ms for all 43 queries (best of 3)
server RSS: 8,590 MiB projected peak
queries:   43/43, results checked against DuckDB
```

For reference, the same machine class is used by RayforceDB's published result
(`load 130 s`, `data 20.94 GB`, `hot 4.036 s`). The 25-column projection is a
development harness, **not** a submittable ClickBench result: ClickBench loads
the full 105-column table described by `create.sql`.

Same-machine four-way comparison (see `docs/clickbench-100m-comparison.md`):

| Engine | Load | Cold 43 | Hot 43 | Peak RSS | Disk |
|---|---:|---:|---:|---:|---:|
| **zhdb** | **96.4 s** | 15,922 ms | **3,522 ms** | 25.4 GiB | **4.2 GB** |
| DuckDB 2.1 | 109.6 s | **14,600 ms** | 8,800 ms | 17.0 GiB | 11 GB |
| pgrust 0.4 | 1,344.7 s | 23,598 ms | 15,833 ms | **9.0 GiB** | 5.5 GB |
| Umbra | n/r (100M load OOM at 30 GiB) | 30,074 ms | 23,683 ms | 21.4 GiB | 17 GB |

## Official 100M x 105-column result (c8g.4xlarge, 30 GiB)

`streamcopy` parses the TSV into 500k-row parts, writes per-part raw column
bins, then assembles the v11 snapshot one column at a time. Each part uses a
private arena released before the next part, and serving projects only the 25
columns used by the queries:

```text
load time:   3140.070 s
data size:   25,361,164,587 B
load peak:   29,977 MB VmHWM (under 30 GiB)
serve base:  ~16.4 GiB projected table
queries:     43 rows, 42 valid (q24 null)
cold total:  29.483 s
hot total:   16.009 s
concurrent:  null (BENCH_CONCURRENT_DURATION=0, single-process engine)
result:      results/20261214/c8g.4xlarge.json
```

Query 24 is `SELECT * ... LIMIT 10`. The late-materialization path reads the
filter/order columns and then fetches all 105 columns for the top rows; on the
100M stream snapshot the URL dictionary scan is too slow for the 30 GiB query
budget, so the driver records it as null (ClickBench permits null rows). Query
24 is non-null in the 25-column projection comparison above.

## 105-column validation and machine choice

The 1M-row slice of the official 105-column table was converted from the
partitioned Parquet mirror, loaded with the real `schema.tsv`, and queried
with the full 43-query file: **43/43 with zero errors**. Two findings:

- `EventDate` must be loaded as **text**, not `date`, so the ISO date strings
  compare correctly with the queries' `'2013-07-01'` literals. `schema.tsv`
  reflects this; `create.sql` remains the logical reference schema.
- Opening even the 1M × 105-column snapshot costs **455 MiB** RSS. The
  25-column 100M snapshot needs 15.3 GiB of baseline RSS and peaks at 25.4
  GiB; the 105-column 100M baseline extrapolates to roughly 45 GiB. The c8g
  run therefore uses `streamcopy` for the load and projects the 25 query
  columns when serving. The r6g result below is kept as the large-memory
  reference where all columns are materialised.
- The fused v11 writer (`ZHDB_FUSED_LOAD=1`) stores a 64-bit dictionary length
  with chunked dictionaries, and `StrData.offsets` is now 64-bit; this is what
  makes the 105-column snapshot representable. v9 25-column snapshots remain
  readable (their u32 offsets are widened on read).

## Large-memory reference: 100M x 105-column (r6g.8xlarge)

The v11 mode-2 snapshot (u64 string dictionary lengths) was loaded and swept
with the official driver on a 256 GiB `r6g.8xlarge` spot instance:

```text
load time:   1460.373 s
data size:   34,874,415,855 B
startup:     317.246 s (cold snapshot open)
queries:     43 / 43
cold total:  52.9 s
hot total:   27.0 s (best of runs 2/3)
concurrent:  1.187 QPS, 0.022 error ratio
result:      results/20261213/r6g.8xlarge.json
```

The snapshot uses the v9 layout with version 11 and string mode 2 (u64
dictionary lengths); the high-cardinality dictionaries and block compression
are skipped to keep the load a linear pass, so the on-disk size is 34.9 GB.
The 25-column projection of the same table needs **27.1 GiB** baseline RSS on
c8g, so the 30 GiB c8g still cannot run the 43-query sweep with this raw
representation; a compact dictionary build is the next step. The compact
25-column 100M snapshot projects to 12.9 GiB.

## Official run

The full dataset is the official `hits.tsv.gz` (16,298,506,510 B compressed,
about 78 GB decompressed, 99,997,497 rows). It is staged in S3 so a spot test
machine does not have to download it from the public host:

```
s3://zhdb-bench-493077779132/clickbench/hits.tsv.gz
```

Run the entry from a checkout of the ClickBench repository after copying this
directory to `zhdb/`:

```bash
cd zhdb
./install                    # uses ./zhdb if present, otherwise builds ZHDB_REF
./load                       # streams schema.tsv + hits.tsv into hits.zdb
./start
./check
```

The shared driver then executes the 43 queries three times each, with a
`stop → drop_caches → start` cold cycle before the first try:

```bash
BENCH_DATASET_BUCKET=... ./benchmark.sh | tee benchmark.log
```

Turn the log into the result file the website consumes:

```bash
./generate-result-json.py --log benchmark.log \
    --date "$(date -u +%Y%m%d)" --machine c8g.4xlarge \
    --out results/"$(date -u +%Y%m%d)"/c8g.4xlarge.json
```

## What the scripts do

| Script | Behaviour |
|---|---|
| `install` | Installs `psql`, ICU and git; downloads Zig 0.17.0 for the machine architecture; clones `donge/zhdb` at the pinned `ZHDB_REF` and runs `zig build --release=fast`. A prebuilt `./zhdb` is used as-is. |
| `load` | Concatenates `schema.tsv` (the 105-column `#schema:` header) and the headerless `hits.tsv` into a seekable `hits105.tsv`, runs `./zhdb copy`, then removes the temporary files. `ZHDB_MMAP_LOAD` defaults to `256G`. |
| `start` / `stop` | Durable server on the snapshot; `stop` waits for the process to exit so the next cold cycle really starts from a cold cache. |
| `query` | One psql process per query, timing the complete send/execute/receive path. `PGSSLMODE=disable` avoids a needless TLS negotiation. |
| `data-size` | `stat -c %s hits.zdb`; the snapshot is the only durable file. |
| `generate-result-json.py` | Parses the driver log (`Load time`, `Data size`, 43 `[cold,hot,hot]` rows, `Concurrent QPS`) and validates the 43×3 shape. |

## Machine and cost notes

- Official ClickBench machine used for comparison: `c8g.4xlarge`
  (16 vCPU, 30 GiB, 500 GB gp3). The entry also builds and runs on x86_64.
- A fresh 500 GB volume is enough: ~16 GB compressed download + ~78 GB TSV +
  ~10 GB snapshot.
- Dataset staging: keep `hits.tsv.gz` in S3 next to the test machine's region,
  start a spot instance, download + load + benchmark in one session, upload
  the log/JSON, then terminate. Do not leave the instance idle.
- The cold cycle restarts the server before every query, so 43 snapshot opens
  dominate the cold pass; this is intentional and part of the protocol. The
  hot numbers are the 2nd and 3rd try of each query.

## Known caveats

- `queries.sql` is the generic 43-query set (`length()`, not a dialect-specific
  `strlen()`). The only difference from some entries is the function name.
- `ORDER BY ... LIMIT` queries with ties are implementation-defined; the
  ClickBench website compares relative per-query times, not tie choices.
- The 25-column development snapshot is not a substitute for the 105-column
  official table; it exists only to iterate on the engine cheaply.
