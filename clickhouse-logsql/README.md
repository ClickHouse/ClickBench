# ClickHouse (LogsQL)

ClickHouse, queried in [LogsQL](https://docs.victoriametrics.com/victorialogs/logsql/), the query language of VictoriaLogs, through its [LogsQL dialect](https://clickhouse.com/docs/guides/clickhouse/logsql) (`dialect = 'logsql'`, experimental since ClickHouse 26.10).

The installation, the table and the data are those of the [`clickhouse`](../clickhouse) entry: `install`, `start`, `stop`, `check`, `create.sql`, `load` and `data-size` are symbolic links to its files. Only two things differ:

- `query` passes `--enable_logsql_dialect=1 --logsql_table=hits --logsql_time_column=EventTime --dialect=logsql` to `clickhouse-client`, so `_time` is `EventTime`, as in the VictoriaLogs entry (`_time_field=EventTime`);
- `queries.sql` has the 43 queries in LogsQL, one per line.

So the difference from the results of `clickhouse` is what the dialect costs on the same engine and the same data, and the difference from [`victorialogs`](../victorialogs) is the engine under the same queries.

## Queries

The queries are those of the [`victorialogs`](../victorialogs) entry, written by the VictoriaMetrics team. 39 of the 43 are taken as they are. Four are changed, because as of 2026-12-11 (master, 26.12) the dialect returns a wrong answer for three of them and fails on one. The changed queries return the right answers; they should go back to the VictoriaLogs text when the dialect is fixed:

| Query | VictoriaLogs | Here | Why |
|---|---|---|---|
| Q19 | `math floor((_time % 1h)/1m) m` | `math floor((_time % 3600)/60) m` | `_time` in `math` is the value of the `DateTime` column in seconds, not nanoseconds: [ClickHouse#140083](https://github.com/ClickHouse/ClickHouse/issues/140083) |
| Q43 | `math floor(_time / 1m) minute` | `math floor(_time / 60) minute` | the same |
| Q29 | `replace_regexp('...', '$1')` | `replace_regexp('...', '\\1')` | `$1` in the replacement is not substituted: [ClickHouse#140084](https://github.com/ClickHouse/ClickHouse/issues/140084) |
| Q40 | `format if (...) '<Referer>' as Src` | `format '' as Src \| format if (...) '<Referer>' as Src` | the conditional `format` needs the result field to exist: [ClickHouse#140085](https://github.com/ClickHouse/ClickHouse/issues/140085) |

Every query was compared with its SQL counterpart from `clickhouse/queries.sql` on a sample of the dataset (1.5 million rows: all rows with `CounterID = 62` and 1/128 of the rest, so that every filter matches something). The answers are equal, up to the choice among tied rows of the top-N queries, with two exceptions:

- Q43 returns the minute as a number of minutes since the epoch instead of a date and time, as in VictoriaLogs. The counts are equal.
- Q4, `* | avg(UserID)`, is not right in either language. In SQL the sum of the `Int64` values overflows. In the dialect the values that `Float64` cannot hold exactly are skipped: [ClickHouse#140086](https://github.com/ClickHouse/ClickHouse/issues/140086). The query is left as it is: the dialect does not do less work than a correct average needs.

## What to expect from the results

The queries that filter by `{CounterID=62}` and `EventDate` (Q37 to Q43) use the primary key, as in SQL. The known differences from the query plans of the SQL entry:

- A numeric filter such as `UserID:=435090932899640449` or `IsRefresh:=0` is translated to a generic comparison through `toString` and `Decimal256`, which does not use the primary key and is evaluated row by row: [ClickHouse#140087](https://github.com/ClickHouse/ClickHouse/issues/140087). Q20 reads the whole table.
- The stream filter of Q2, `{AdvEngineID!=0}`, compares the column with the string `'0'`, and the query does not get the count without reading the column that the SQL entry gets (`Optimized trivial count with sparsity filter`).
- `sum` and `avg` read their argument through a conversion to `Nullable(Float64)`, so the queries with them (Q3, Q4, Q10, Q28 to Q33) do more work than in SQL. Q30 computes 90 sums, where the SQL entry computes one: there `sum(x + n)` is rewritten to `sum(x) + n * count()`.

The entry installs the latest build, like `clickhouse`, so the results follow the dialect as it changes.
