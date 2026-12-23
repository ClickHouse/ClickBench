ByteVerity MDM v6.0 executes standard ANSI SQL (PostgreSQL / DuckDB semantics) natively over the `hits` table.

Schema & types:
- Table name: `hits` (exact ClickBench 105-column schema).
- `EventDate` is a native `DATE`; `EventTime`, `ClientEventTime`, and `LocalEventTime` are native UTC `TIMESTAMP`.
- Base table columns are non-null; `NULL` arises from outer joins, `NULLIF(...)`, `CASE ... ELSE NULL`, `LAG()` first-row values, or empty aggregates (`SUM`/`AVG`/`MIN`/`MAX` over 0 rows return `NULL`).

Supported SQL dialect:
- String functions (UTF-8 character semantics): `CHAR_LENGTH(s)`, `LENGTH(s)`, `STRLEN(s)`, `SUBSTRING(s, start, len)` (1-based), `LOWER(s)`, `UPPER(s)`, `TRIM(s)`, `LTRIM(s)`, `RTRIM(s)`, `LEFT(s, n)`, `RIGHT(s, n)`, `REPLACE(s, a, b)`, `POSITION(needle IN haystack)`, `STRPOS(haystack, needle)`, `CONCAT(...)`, `CONCAT_WS(...)`, `||`, `LIKE`, `ILIKE`, `REGEXP_REPLACE(s, pat, rep)`.
- Date/time functions: `DATE_TRUNC('minute'|'hour'|'day'|'week'|'month'|'year', expr)`, `EXTRACT(YEAR|MONTH|DAY|HOUR|MINUTE|SECOND|DOW|EPOCH FROM expr)`, date/timestamp comparisons and `INTERVAL` arithmetic.
- Relational SQL: `WITH` CTEs, derived tables, `INNER`/`LEFT`/`RIGHT`/`FULL OUTER`/`CROSS` joins, `GROUP BY`, `HAVING`, `COUNT(*)`, `COUNT(x)`, `COUNT(DISTINCT x)`, `SUM`, `AVG`, `MIN`, `MAX`, `CASE WHEN ... THEN ... ELSE ... END`, `COALESCE`, `NULLIF`, `EXISTS`/`NOT EXISTS`, `IN`/`NOT IN`, scalar & correlated subqueries, `UNION`, `UNION ALL`, `INTERSECT`, `EXCEPT`, `ORDER BY ... ASC|DESC [NULLS FIRST|LAST]`, `LIMIT`, `OFFSET`.
- Window functions: `ROW_NUMBER()`, `RANK()`, `DENSE_RANK()`, `LAG()`, `LEAD()`, `FIRST_VALUE()`, `LAST_VALUE()`, and window `SUM`/`COUNT`/`AVG`/`MIN`/`MAX` with `OVER ([PARTITION BY ...] [ORDER BY ...])`.

Translation rules:
- Keep standard ANSI SQL queries unchanged wherever supported.
- Do NOT emit ClickHouse-specific functions (`lengthUTF8`, `lowerUTF8`, `toStartOfHour`, `uniqExact`, `positionUTF8`, `SETTINGS`, `FORMAT`).
- Prefer `SUM(CASE WHEN ... THEN 1 ELSE 0 END)` over nested `FILTER (WHERE ...)` inside complex arithmetic expressions.
- Keep output columns, ordering, and semantics 100% identical to the source query.
