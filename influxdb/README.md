# InfluxDB

[InfluxDB 3 Core](https://docs.influxdata.com/influxdb3/core/) is the open-source release of InfluxDB. It is written
in Rust, uses Apache DataFusion for SQL, and stores data in Parquet files on the local disk.

## Data loading

There is no import of CSV or Parquet files, so `load.py` sends `hits.tsv` as line protocol over HTTP.

- Every column is a field, there are no tags. Dates and times are strings.
- Rows with the same timestamp and tags replace each other, so every row needs its own timestamp. `load.py` makes a
  synthetic one from the row number, and `EventTime` stays an ordinary column.
- InfluxDB stores data in blocks of 10 minutes, and writes a block to Parquet when rows of a later block arrive. The
  synthetic timestamps are 1.2 ms apart, so a block has 500,000 rows and the table has 200 files. With all the rows in
  one block, they would stay in memory. A query may read at most 432 files (`--query-file-limit`).
- There is no command to write the last blocks to Parquet, and a restart only reads them back into memory. So `load.py`
  writes a few rows with later timestamps to another table, `flush_marker`, until all rows of `hits` are in Parquet.
- The load fails on a rejected write, or if the Parquet files don't have exactly 99,997,497 rows.

## Configuration

Two settings differ from the defaults:

- `--wal-files-per-snapshot 30` (default 600): how many WAL files, one per second, are collected before blocks are written
  to Parquet. With the default, up to 15 minutes of the load are kept in memory.
- `--exec-mem-pool-size 60%` (default 20%): the memory for queries. InfluxDB does not spill to disk, so a query that
  needs more memory fails.

The upload of telemetry is off.

## Queries

These are the standard queries. Q19 and Q43 cast `EventTime`, which is a string, to a timestamp. Unquoted names are
folded to lowercase, so the columns have lowercase names.
