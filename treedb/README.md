# TreeDB

[TreeDB](https://github.com/tree-db/treedb) ([treedb.dev](https://treedb.dev), [releases](https://github.com/tree-db/treedb/releases)) is an open-source ([MIT](https://github.com/tree-db/treedb/blob/main/LICENSE)) embedded and client-server database written in Go with a native columnar engine and PostgreSQL v3 wire protocol server (`treedb-pgwire`). Run `./benchmark.sh` from this directory on Ubuntu 24.04 (`x86_64` or `arm64`).

## Scripts

- `install` installs the checksum-verified Go `1.26.12` toolchain, builds `treedb-pgwire` (`CGO_ENABLED=0`) from the pinned [`9aa56909`](https://github.com/tree-db/treedb/tree/9aa5690923d0c2e12839a031cdf63effff874ee7) commit, installs `postgresql-client`, and configures a `systemd` service listening on `127.0.0.1:5432` with `-durability durable`, `-default-engine column`, `-compression-profile auto`, and `-copy-from-roots "${PWD}"`. On `< 4 GiB` RAM hosts (such as `t3a.small`), `install` enables a temporary 4 GiB build-only swapfile during `go build` (with `-gcflags="all=-c=1 -dwarf=false"`) and disables/removes it before `install` exits so the benchmark runs with zero swap.
- `load` recreates the `hits` table (`create.sql`, using `ENGINE = column WITH (omit_primary_key_index = true) ORDER BY (CounterID, EventDate, UserID)`), loads `hits.parquet` via `COPY hits FROM '$PWD/hits.parquet' (FORMAT parquet, COMPACT true)` (where `COMPACT true` merges and globally sorts the ingested columnar parts by `(CounterID, EventDate, UserID)` inside the timed load), asserts the exact 99,997,497 row count, removes `hits.parquet`, and runs `sync`.
- `queries.sql` is identical to `postgresql/queries.sql` (standard PostgreSQL SQL dialect).
- `query` executes each query over TCP via `psql -h 127.0.0.1 -p 5432 -U postgres` and reports server+client timing from `\timing`.
- `data-size` reports the total on-disk bytes under `/var/lib/treedb`.
- `benchmark.sh` delegates directly to `../lib/benchmark-common.sh` (`download-hits-parquet-single`), including cold stop/drop-caches/start cycles, startup measurement, and the 10-connection concurrent QPS benchmark.

## Engine Notes

- **Per-part column statistics:** TreeDB's columnar part format stores per-part `ColumnStats` at load/compaction time (row count, non-null count, 128-bit overflow-safe integer sum, and min/max). Unfiltered global `COUNT`, `SUM` (including `SUM(col + c)`), `AVG`, `MIN`, and `MAX` queries are answered from part metadata without decoding column payloads (`query/exec_columnar_meta.go`), which accelerates Q1, Q3, Q4, Q7, and Q30 (1-based numbering).
- **Anchored `REGEXP_REPLACE` compilation & bounded-memory spill:** `query/regexp_anchored_capture.go` compiles general anchored `^...(...)...$` `REGEXP_REPLACE` patterns into a linear-time byte matcher preserving Go RE2 semantics (with zero benchmark-specific pattern hardcoding) and evaluates dictionary-encoded columns directly over unique dictionary entries. High-cardinality computed-string `GROUP BY` queries automatically spill hash partitions to disk when approaching `-max-memory-bytes`, keeping all 43 queries within memory limits even on 2 GiB `t3a.small` hosts.
