# Apache Solr

Solr 10.1.0 from the binary release, one node in SolrCloud mode (the default), with the default settings, except:

- the `sql` module is enabled, for the `/sql` handler;
- the JVM heap is half of the memory, at most 31 GB (the default is 512 MB);
- the timeouts of streaming requests are raised in `install`, so that Q28 and Q29 can finish on the full data.

The collection has one shard and one replica. `conf/schema.xml` maps every column to a string, numeric or date field
with docValues. `conf/solrconfig.xml` has no query result cache.

The data (`hits.json.gz`) is loaded through `/update` (`load.py`: batches of 10000 documents, eight requests in flight),
followed by one commit, and `load` checks that all 99997497 documents are searchable. As in the Elasticsearch and
OpenSearch entries, the load time includes the download. The data size is the index and the transaction log.

`queries.sql` holds one request per query. `query` picks the endpoint from the first word of the line, and reports the
time of the whole HTTP request:

- `SELECT`: [Solr SQL](https://solr.apache.org/guide/solr/latest/query-guide/sql-query.html) (`/sql`), 34 queries;
- `{`: a [JSON request](https://solr.apache.org/guide/solr/latest/query-guide/json-request-api.html) (`/query`);
- anything else: a [streaming expression](https://solr.apache.org/guide/solr/latest/query-guide/streaming-expressions.html) (`/stream`).

The other nine queries are JSON requests or streaming expressions, because Solr SQL does not run them:

- a group key that is a function or an arithmetic expression (Q19, Q36, Q43), or a `CASE` (Q40);
- `MIN` of a string column (Q22, Q23);
- `STRLEN` (Q28), `REGEXP_REPLACE` (Q29) and `SUM` of an expression (Q30).

Differences from ClickBench's SQL:

- Q9 adds `WHERE RegionID IS NOT NULL`: without a `WHERE` clause Solr SQL fails on it.
- `LIMIT x OFFSET y` (Q39-Q43) is written as `LIMIT x+y`: Solr SQL drops the offset of an aggregation.
- `AVG` of an integer column casts to `DOUBLE`: Solr SQL otherwise returns an integer.
- Q28 and Q29 measure string length in characters, not bytes.
- Q43 returns every minute of the range, not only the requested page.
- With several group keys and a `LIMIT`, Solr SQL keeps only the top values of each key (1.25 times the limit), so
  such a query can miss a group.
- `SELECT *` (Q24) also returns Solr's `id`, `score`, `_version_`, `_root_` and `_query_`.

The streaming expressions run in one thread, so Q28 and Q29 grow about linearly with the number of rows. Q19 and Q29 keep
their groups in memory and may fail on the full data set.
