# TreeDB

[TreeDB](https://github.com/tree-db/treedb) ([treedb.dev](https://treedb.dev), [releases](https://github.com/tree-db/treedb/releases)) is an open-source ([MIT](https://github.com/tree-db/treedb/blob/main/LICENSE)) embedded and client-server database written in Go with a native columnar + structured JSON engine and PostgreSQL v3 wire protocol server (`treedb-pgwire`). Run `./benchmark.sh <1|10|100|1000>` from this directory on Ubuntu 24.04 (`x86_64` or `arm64`).

## Design & Structure Retention

- **Hybrid columnar + lossless JSON retention (`retains_structure: "yes"`):** `ddl.sql` declares the five hot analytical paths (`kind`, `commit.operation`, `commit.collection`, `did`, `time_us`) as typed columnar fields (`ENGINE = column`) sorted by `(kind, operation, collection, did, time_us)` while `document_format = 'json'` and `retained_payload = 'non-column'` store all remaining arbitrary JSON fields, nested objects/arrays, key order, and deep nesting (including 2,163-level nested documents and `\u0000` string escapes) in compressed `semantic-stream-v1` blocks. Full JSON documents remain reconstructible from the declared columns and retained payload stream.
- **Single-pass parallel NDJSON.gz load:** `load` stages symlinks for the first `$BENCH_FILES` `.json.gz` files in `$BENCH_DATA_DIR` and executes a single parallel `COPY bluesky FROM '.../file_*.json.gz' (FORMAT ndjson, ON_ERROR ignore, COMPACT true)` over `psql`, skipping truncated/corrupted lines while merging and globally sorting columnar parts once inside the timed load.
- **Cold/warm query execution:** `queries.sql` uses standard PostgreSQL SQL executed over TCP via `psql -h 127.0.0.1 -p 5432 -U postgres` across the shared driver's `stop` -> `drop_caches` -> `start` cold cycle and warm repeats.
