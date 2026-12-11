# ClickHouse (Kusto)

ClickHouse, queried in [KQL](https://learn.microsoft.com/en-us/kusto/query/) (Kusto Query Language) through its [KQL dialect](https://clickhouse.com/docs/guides/clickhouse/kusto-query-language) (`dialect = 'kusto'`, Beta since ClickHouse 26.10).

The installation, the table and the data are those of the [`clickhouse`](../clickhouse) entry: `install`, `start`, `stop`, `check`, `create.sql`, `load` and `data-size` are symbolic links to its files. Only two things differ:

- `query` passes `--enable_kusto_dialect=1 --dialect=kusto` to `clickhouse-client`;
- `queries.sql` has the 43 queries in KQL, one per line.

So the difference from the results of `clickhouse` is what the dialect costs on the same engine and the same data.

## Queries

The queries were written for this entry, and every one was compared with its SQL counterpart on a sample of the dataset (1.5 million rows: all rows with `CounterID = 62` and 1/128 of the rest, so that every filter matches something). The answers are equal, up to the choice among tied rows of the `top` queries and up to `strlen` (see below).

How the SQL constructs are written:

| SQL | KQL |
|---|---|
| `COUNT(*)` | `count` operator, or `count()` in `summarize` |
| `COUNT(DISTINCT x)` | `uniqExact(x)` (see below) |
| `GROUP BY ... ORDER BY c DESC LIMIT 10` | `summarize ... by ... \| top 10 by c desc` |
| `x <> ''` | `x != ''` |
| `URL LIKE '%google%'` | `URL contains_cs 'google'` |
| `length(URL)` | `strlen(URL)` |
| `extract(minute FROM EventTime)` | `datetime_part('minute', EventTime)` |
| `DATE_TRUNC('minute', EventTime)` | `bin(EventTime, 1m)` |
| `REGEXP_REPLACE(Referer, '...', '\1')` | `replace_regex(Referer, @'...', @'\1')` |
| `CASE WHEN c THEN a ELSE b END` | `iff(c, a, b)` |
| `EventDate >= '2013-07-01' AND EventDate <= '2013-07-31'` | `EventDate between (datetime(2013-07-01) .. datetime(2013-07-31))` |
| `ORDER BY PageViews DESC LIMIT 10 OFFSET 1000` | `top 1010 by PageViews desc \| top 10 by PageViews asc \| sort by PageViews desc` |

Notes:

- **Exact distinct count.** Kusto's `dcount` is an estimate (ClickHouse maps it to `uniq`), and its exact `count_distinct` is not in the dialect yet ([ClickHouse#140080](https://github.com/ClickHouse/ClickHouse/issues/140080)). The dialect passes names it does not know to ClickHouse, so the queries call the ClickHouse aggregate function `uniqExact`, which is what `COUNT(DISTINCT x)` is in SQL. It should become `count_distinct` once the dialect has it.
- **`OFFSET`.** KQL has no offset, and the dialect has neither `serialize` nor `row_number`. The ten smallest of the first 1010 rows are the rows 1001 to 1010 of the order.
- **`strlen` counts characters**, while `length` of ClickHouse SQL counts bytes, so the averages in Q28 and Q29 are smaller than those of the `clickhouse` entry. `string_size`, the size in bytes, also counts characters in the dialect ([ClickHouse#140082](https://github.com/ClickHouse/ClickHouse/issues/140082)).
- **Names.** The sums of Q30 and the group expressions of Q36 are named explicitly: the automatic names of unnamed expressions collide ([ClickHouse#140081](https://github.com/ClickHouse/ClickHouse/issues/140081)).

## What to expect from the results

Most queries are translated to the same SQL as in `clickhouse/queries.sql` and get the same query plan. The known exception as of 2026-12-11 (master, 26.12):

- The dialect wraps the predicate of `where` in `toBool`, and the primary key analysis does not see through it ([ClickHouse#124387](https://github.com/ClickHouse/ClickHouse/issues/124387)). Q20 and Q37 to Q43, which the SQL entry answers by reading the granules of `CounterID = 62` (or of one `UserID`), read the whole table here. For the same reason the predicate is not split for `PREWHERE` (it is moved there as one piece or not at all), and Q2 does not get the count without reading the column that the SQL entry gets (`Optimized trivial count with sparsity filter`).

The entry installs the latest build, like `clickhouse`, so the results follow the dialect as it changes.
