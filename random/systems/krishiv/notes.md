Krishiv speaks the Spark SQL dialect (ANSI mode), as in `spark/queries.sql`.

- Types in `CAST`: `DOUBLE`, not `DOUBLE PRECISION`; `STRING`, not `VARCHAR`
  or `TEXT` (`VARCHAR` without a length is an error); `BIGINT`, `INT`,
  `DECIMAL(p, s)`, `DATE`, `TIMESTAMP`.
- `EventTime`, `ClientEventTime` and `LocalEventTime` are `TIMESTAMP`, and
  `EventDate` is `DATE`, in the `hits` view.
- `SUM` of a `BIGINT` raises an overflow error instead of wrapping: sum
  `CAST(x AS DECIMAL(38, 0))` where the sum can exceed the 64-bit range.
- An alias of the `SELECT` list can be used by the later expressions of the
  same list and in `GROUP BY`, `HAVING` and `ORDER BY`, but not in `WHERE` or
  `ON` of the same query block: repeat the expression there.
- String concatenation is `||` or `concat`; `length` counts characters.
