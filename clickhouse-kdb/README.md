# ClickHouse (kdb+ splayed table)

An experiment: ClickHouse over a table in the on-disk format of kdb+, written and read by ClickHouse itself. No software of KX takes part in it.

The `kdb` table function and the `KDB` table engine are in a pull request of ClickHouse that is not merged yet: https://github.com/ClickHouse/ClickHouse/pull/140426. So `install` builds ClickHouse from a commit of that pull request, in the image and with the options of the release build of the ClickHouse CI, but without the parts in Rust, which the benchmark does not use. The official builds of ClickHouse are also optimized with profiles (PGO, BOLT), which this build is not, so it is a few percent slower than the builds that the other ClickHouse entries install.

## What is measured

- `load` reads `hits.parquet` through a `File(Parquet)` table that has the types of the dataset, and writes the rows into a splayed kdb+ table with `INSERT INTO FUNCTION kdb('hits') SELECT ...`. The result is the directory `hits`: a file of every column, a file with the strings of every column of strings, and the file `.d` with the names of the columns. The files are not compressed, as kdb+ writes them by default.
- The 43 queries read the table directly with the table function: `FROM kdb('hits')`. There is no `CREATE TABLE`: every query finds the columns and their types in the files.
- `data-size` is the size of that directory.

The types of the columns:

| The dataset | kdb+ | What `kdb('hits')` gives |
|---|---|---|
| `BIGINT` | `long` | `Int64` |
| `INTEGER` | `int` | `Int32` |
| `SMALLINT` | `short` | `Int16` |
| `TEXT`, `VARCHAR`, `CHAR` | a list of characters | `String` |
| `TIMESTAMP` | `timestamp` (nanoseconds) | `DateTime64(9, 'UTC')` |
| `Date` | `date` | `Date32` |

## Variants

- [`clickhouse-kdb-lz4`](../clickhouse-kdb-lz4): the files are compressed.
- [`clickhouse-kdb-sorted`](../clickhouse-kdb-sorted): the rows are in the order of the key of the table of the `clickhouse` entry, and the file of the first column of the key has the attribute `s#` of kdb+.

The results of 2026-12-13 were measured before the pull request had `PREWHERE`: the conditions of a query were calculated after all its columns were read. The results of 2026-12-15 are measured with the commit e55cb1db5fd5, where the columns of the conditions are read first and the others only for the rows that are left.

## Settings

The server runs with its default configuration, as the `clickhouse-parquet` entry does, and two settings in `users.yaml`:

- `enable_kdb = 1`: the table function is experimental.
- `schema_inference_make_columns_nullable = 0`: nothing in the files of a kdb+ table tells if a column has nulls (a null of kdb+ is a value of the type), so the columns that the table function finds are `Nullable` by default. The columns of the dataset are `NOT NULL`, as in the `CREATE TABLE` queries of the other entries.

## The existing `kdb` entry

The [`kdb`](../kdb) entry runs KDB-X itself over a table in the same format. Its license does not allow publishing its results, so there are none, and this entry is not a comparison with it.
