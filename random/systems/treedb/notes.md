TreeDB executes standard PostgreSQL-compatible SQL natively over the `hits` table via `treedb-pgwire`.

Schema and types:
- Table name: `hits` (exact ClickBench 105-column schema in `treedb/create.sql`).
- `EventDate` is a native `DATE`; `EventTime`, `ClientEventTime`, and `LocalEventTime` are native UTC `TIMESTAMP`.
- Base table columns are `NOT NULL`; `NULL` arises from outer joins, `NULLIF(...)`, `CASE ... ELSE NULL`, `LAG()`/`LEAD()` boundary rows, or empty aggregates (`SUM`/`AVG`/`MIN`/`MAX` over 0 rows return `NULL`).
- Arithmetic `/` performs floating-point division (matching ClickHouse reference semantics) and returns `NULL` on division by zero.

Supported SQL dialect:
- String functions (UTF-8 character semantics): `LENGTH(s)`, `CHAR_LENGTH(s)`, `CHARACTER_LENGTH(s)`, `SUBSTRING(s, start, len)` / `SUBSTR(s, start, len)` (1-based), `LOWER(s)`, `UPPER(s)`, `TRIM(s)`, `BTRIM(s)`, `LTRIM(s)`, `RTRIM(s)`, `LEFT(s, n)`, `RIGHT(s, n)`, `REPLACE(s, a, b)`, `STRPOS(haystack, needle)`, `CONCAT(...)`, `CONCAT_WS(...)`, `||`, `LIKE`, `ILIKE`, `REGEXP_REPLACE(s, pat, repl)` (Go/RE2 regex syntax, e.g., `\1` for capture groups).
- Date/time functions: `DATE_TRUNC('minute'|'hour'|'day'|'week'|'month'|'year', expr)`, `EXTRACT(YEAR|MONTH|DAY|HOUR|MINUTE|SECOND|DOW|EPOCH FROM expr)`, date/timestamp comparisons, and `INTERVAL` arithmetic.
- Relational SQL: `WITH` CTEs, derived tables, `INNER`/`LEFT`/`RIGHT`/`FULL OUTER`/`CROSS` joins, `GROUP BY`, `HAVING`, `COUNT(*)`, `COUNT(x)`, `COUNT(DISTINCT x)`, `SUM`, `AVG`, `MIN`, `MAX`, `CASE WHEN ... THEN ... ELSE ... END`, `COALESCE`, `NULLIF`, `EXISTS`/`NOT EXISTS`, `IN`/`NOT IN`, scalar and correlated subqueries, `UNION`, `UNION ALL`, `INTERSECT`, `EXCEPT`, `ORDER BY ... ASC|DESC [NULLS FIRST|LAST]`, `LIMIT`, `OFFSET`.
- Window functions: `ROW_NUMBER()`, `RANK()`, `DENSE_RANK()`, `LAG()`, `LEAD()`, `FIRST_VALUE()`, `LAST_VALUE()`, `NTH_VALUE()`, and window `COUNT`/`SUM`/`AVG`/`MIN`/`MAX` with `OVER ([PARTITION BY ...] [ORDER BY ...] [ROWS|RANGE|GROUPS ...])`.

Translation rules:
- Use standard PostgreSQL SQL (`treedb/queries.sql` is identical to `postgresql/queries.sql`).
- Do NOT emit ClickHouse-specific functions or syntax (`lengthUTF8`, `lowerUTF8`, `upperUTF8`, `substringUTF8`, `positionUTF8`, `toStartOfHour`, `toStartOfMinute`, `uniqExact`, `SETTINGS`, `FORMAT`).
- Use `STRPOS(haystack, needle)` instead of `POSITION(needle IN haystack)` if translating substring position checks.
- Preserve output columns, column order, row order, limits, and standard NULL semantics identically to the source query.
