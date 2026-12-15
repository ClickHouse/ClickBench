# ClickHouse (kdb+ splayed table, sorted)

The same experiment as [`clickhouse-kdb`](../clickhouse-kdb), with one difference: the rows of the table are in the order of a key, `CounterID, EventDate, UserID, EventTime, WatchID`, which is the key of the table of the [`clickhouse`](../clickhouse) entry.

- `load` creates a `KDB` table over the directory `hits` with `ORDER BY (CounterID, EventDate, UserID, EventTime, WatchID)` and inserts the rows of `hits.parquet` in this order (`INSERT ... SELECT ... ORDER BY`, so the load includes sorting the dataset). A `KDB` table with a key writes the attribute `s#` (sorted) of kdb+ to the file of the first column of its key, `CounterID`. The table is dropped then, and its files stay.
- The queries are the same as in `clickhouse-kdb`: `FROM kdb('hits')`. The table function finds the attribute in the file of `CounterID`, and a query with a condition on this column reads only the rows that the condition can hold for: it searches for them by halving, as kdb+ does in a column with `s#`.
- The columns of a key are declared with the types that have the order of the values of kdb+ (`Date32` for a date, `DateTime64` for a timestamp), so `load` converts `EventDate` and `EventTime`. The files are the same as the ones that `clickhouse-kdb` writes for `Date` and `DateTime`, and the table function gives the same types for both entries.

The files are not compressed. `install`, the configuration of the server and the queries are shared with `clickhouse-kdb`.

No software of KX takes part in it.
