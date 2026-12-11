Parseable's query endpoint uses DataFusion SQL over the table `hits`.

- Quote ClickBench column names with double quotes.
- Use `DATE_TRUNC('unit', expression)` and `EXTRACT(unit FROM expression)` for
  date/time operations, following `parseable/queries.sql`.
- The HTTP query time window is supplied by the query wrapper and is not part
  of the SQL text.
- Randomized runs use one quarter of host memory for DataFusion queries, enable
  resource-pressure checks at 70%, and use a 600-second server-side timeout.
- The standard benchmark keeps Parseable's product memory defaults. Its start
  script only sets DataFusion target partitions to the logical CPU count.
- Preserve output column order, row order, limits, and standard NULL semantics.
- If DataFusion cannot express a query with identical results, mark it
  unsupported instead of approximating it.
