Parseable's query endpoint uses DataFusion SQL over the table `hits`.

- Quote ClickBench column names with double quotes.
- Use `DATE_TRUNC('unit', expression)` and `EXTRACT(unit FROM expression)` for
  date/time operations, following `parseable/queries.sql`.
- The HTTP query time window is supplied by the query wrapper and is not part
  of the SQL text.
- Preserve output column order, row order, limits, and standard NULL semantics.
- If DataFusion cannot express a query with identical results, mark it
  unsupported instead of approximating it.
