# ZeroDuck

[ZeroDuck](https://github.com/kamikaz1k/zeroduck) is a Parquet reader written
in ZeroLang for Linux ARM64. On a Graviton machine such as `c8g.4xlarge`,
run `./benchmark.sh` in either directory.

| Directory | Input |
| --- | --- |
| `zeroduck` | `hits.parquet` |
| `zeroduck-partitioned` | `hits_0.parquet` through `hits_99.parquet` |

`install` builds the default SQL reader from a pinned revision using the
checksum-verified ZeroLang packer. Each query starts a fresh native process
that reads the files in place as table `t`. The timer includes startup,
SQL parsing, execution and CSV output. For the separate startup measurement,
`SELECT COUNT(*) FROM t WHERE EventDate IS NULL` lets the reader skip row
groups using Parquet statistics. ZeroDuck requires a table for `SELECT`.

Both entries submit all 43 queries to the [SQL reader](https://github.com/kamikaz1k/zeroduck/blob/5f97ac9b77f11319b39c7956045887d653d7bdbe/engine/sql/README.md).
`EventDate` uses the file's integer days since 1970-01-01, including for
the date range predicates. Counting from 1, queries 1, 2, 5–9, 11, 13–15,
21, 37 and 38 completed on the full dataset. The driver records `null`
when the reader rejects a query or exceeds its fixed grouping limits.
