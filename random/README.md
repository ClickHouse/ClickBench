# Randomized ClickBench

A variant of ClickBench that cannot be overfitted. Instead of the fixed 43
queries on the fixed dataset, every run takes new random queries, written by a
language model, on a new random dataset, made from the original one by
`clickhouse-obfuscator` with a random seed. Nobody knows the queries or the
data before the run, so there is nothing to tune a system for, except being
good at analytical SQL in general.

Because the queries change from run to run, results of different runs are not
comparable. The unit of the benchmark is a **group**: several systems (for
example, ten) on several machine types (for example, two), all with the same
queries and the same data. The comparison is within the group.

## How it works

1. **Queries.** The launcher (a GitHub Actions job) asks a model for several
   batches of candidate queries, three times as many as needed. Every batch
   has its own prompt with randomly drawn parameters: a persona, the SQL
   features to emphasize (joins, `IN` and `EXISTS` subqueries, correlated
   subqueries, window functions, CTEs, set operations...), the columns to
   prefer, a few random words and a nonce. The PRNG is seeded with the seed of
   the group. The current models don't accept sampling parameters such as
   temperature, so the prompt is the source of entropy.

   Every candidate runs with the pinned ClickHouse on a small dataset of the
   same kind. A candidate is dropped if it is not a single `SELECT` with
   `ORDER BY`, aggregates large integers with `SUM`/`AVG` (the result would
   depend on overflow), fails, takes too long, returns no rows or more than
   100, or returns different results with different numbers of threads and
   block sizes (the result is not fully determined). ClickHouse runs every query as adapted for it:
   even with the settings of the standard semantics, it differs from the
   standard in a few places (byte-wise string functions, two problems of
   correlated subqueries), so the model rewrites the query by the rules of
   `systems/clickhouse/notes.md` (`lengthUTF8` for `LENGTH`, an alias for an
   outer CTE in a correlated subquery, `COALESCE(..., 0)` for a correlated
   `COUNT`), and `lib/sqlrewrite.py` replaces the string functions once more.
   The reference and the ClickHouse entries (`DIALECT=clickhouse`) run this
   adaptation. The final set is sampled
   from the valid candidates to cover the features evenly
   (`generate-queries.py`).

2. **Translation.** The queries are written in portable SQL. A system whose
   ClickBench `queries.sql` differs from ClickHouse's gets them translated by
   the model (`translate-queries.py`). The model learns the dialect from the
   system's own ClickBench entry, its 43 queries side by side with
   ClickHouse's, and from its `create*` files. For a system that doesn't
   speak SQL (Rayforce), `random/systems/<system>/docs` lists the
   documentation of its language. A query that the target can't express
   counts as an error of the system.

3. **Data.** Every machine generates the dataset itself, from the seed of the
   group (`lib/generate-data.sh`). It downloads the 100 files of the original
   partitioned dataset and takes the model of the obfuscator committed in
   `models/<ClickHouse version>/` (trained by `lib/train-model.sh` on a sample
   of 2 million rows; a model has no seed, only the statistics of the data).
   Then it transforms every file in parallel, with the same model and seed,
   looping over the source as many times as needed for the requested number
   of rows (one billion by default). Every value of a column is transformed
   with a key derived from the seed and the column name, so the data stays
   consistent across files: a `UserID` is the same in all of them. With the
   same seed and ClickHouse version, every machine gets the same data. The
   files are written in the format the system loads, with the names and the
   physical layout of the original files (`lib/make-format.sh`), so the
   system's own load scripts work unchanged.

4. **Run.** The system is installed, started and loaded with its own scripts
   from the main benchmark. Then the dispatcher (`lib/driver.py`) takes the
   list of queries and repeats it (3 times by default). It orders the list
   pseudorandomly, by a hash of the query id, the repeat number and the seed,
   which gives the same order on every system. It hands every query to the
   next free worker (4 by default). There are no cold and hot runs; what
   counts is the total time. Every execution records its time, its status,
   and its output in the system's own format.

5. **Validation.** After the run, the system is stopped. ClickHouse computes
   the reference results on the same data, with settings that give the
   standard SQL semantics (`lib/reference-settings`), and every output is
   compared with them (`lib/validate.py`). The outputs come in many formats
   (tables with borders, CSV, JSON, S-expressions), so the comparison doesn't
   parse them. It looks for the values of the reference, cell by cell, in the
   same order, with only separators in between. It tolerates other notations
   of numbers, float precision, booleans as `true`/`false`, ISO times,
   differences of escaping and quoting, and a few mangled characters (U+FFFD).
   An execution is `ok`, `wrong` (with "order" if only the order of the rows
   differs), `error`, `timeout`, `unsupported`, or `unverified` (no reference
   result).

The machine sends one JSON document with all of this to the sink
(`sink.data`, `kind = 'random-benchmark'`). `report.py` builds the comparison
of the group.

## Running

Run the **Run the randomized benchmark** workflow with the systems and the
machines. It needs the repository secret `ANTHROPIC_API_KEY` (or
`OPENAI_API_KEY` with `llm: openai`). The job summary shows the group id.
When the machines are done, run **Report the randomized benchmark** with the
group id.

From a checkout, with AWS credentials:

```bash
SYSTEMS="clickhouse duckdb-parquet-partitioned rayforce" MACHINES="c6a.4xlarge c8g.4xlarge" random/launch.sh
random/report.py <group>
```

`DRY_RUN=1` generates and translates the queries without launching anything.
Without an API key, `RANDOM_LLM_BACKEND=claude-cli` uses the local `claude`
command.

Parameters (workflow inputs, or environment variables of `launch.sh`): the
number of rows (`RANDOM_ROWS`, default 1000000000), of queries
(`RANDOM_QUERIES`, 100), of concurrent workers (`RANDOM_PARALLEL_QUERIES`, 4),
of repeats (`RANDOM_REPEATS`, 3), and the time limit of a query
(`RANDOM_QUERY_TIMEOUT`, 600 s).

## The report

For every machine type, the systems are ranked by the **geomean** of their
relative times, which is close to the ClickBench page, except that it takes
the average time of every query instead of the best one. The average accounts
for the concurrency and smooths over the first, colder runs.

1. For every system and query, take the average time of its runs. A failed
   run (a wrong result, an error, a timeout, a query the system can't
   express) counts as 5× the slowest correct run of that query in the group.
2. Divide it by the best system's average as `(0.01 + time) / (0.01 + best)`,
   with the constant of ClickBench, so that very short queries don't
   dominate. Queries on which every system fails are skipped.
3. Take the geometric mean of these ratios over the queries. 1 means the best
   on every query; lower is better.

The table also shows the **total time** (the wall clock of all runs with the
concurrent workers), the **penalized time** (the total time plus the query
timeout for every failed run, divided by the number of workers), the counts of
correct, wrong, failed and unverified runs, the load time and the data size.
Then comes a matrix of the queries that failed somewhere. If most systems
disagree with the reference on a query, the report says so: the query or the
reference may be wrong. The formulas are in `lib/metrics.py`.

`report.py <group> --output <dir>` also writes `report.html`, a
self-contained page in the style of the ClickBench page (`lib/report_html.py`).
It has selectors of the machines, the systems and the metric, recomputed for
the selected systems, the summary with the bars of ClickBench (a system that
failed entirely, even in the load, or on every query has a black bar and a
skull and crossbones, as on JSONBench), the detailed
comparison of queries and systems colored as on ClickBench, and every query in
detail: its SQL, the translation for every system, the time and status of
every run, the errors and the beginning of the outputs. The workflow **Report the randomized benchmark** publishes it
on pastila.nl (`--publish`), links it in the job summary, and keeps it in the
artifact.

## The whitepaper

When a group is finished, the workflow **Write the whitepaper of the
randomized benchmark** writes three documents about it, each one a single
self-contained file:

- `randomized-clickbench-<group>-whitepaper.html`, the report;
- `randomized-clickbench-<group>-whitepaper.pdf`, the same report on A4 pages,
  with page numbers in the table of contents and with bookmarks;
- `randomized-clickbench-<group>-presentation.html`, the slides: they fit the
  window, the arrow keys or a click turn them, `F` is the full screen.

The report has a table of contents, the abstract with the results, the task
(the systems, the machines, the dataset, the queries, the procedure and the
metrics), the summary results (the ranking, the correctness and stability,
the load and the storage, the requirements of the categories), the analysis
(the distribution of the relative times, every query of every system on one
chart, the features of SQL, the systems one by one and against each other,
the failures), every query in detail (its formatted SQL and the time and
outcome of every system), the links to the logs of every machine, the
commands that reproduce the run, and the limitations.

`whitepaper/build.py <results file>` makes the documents from the stored
results of the group (see below) and from the logs in the sink. The numbers,
the tables and the charts are computed (`whitepaper/model.py`, `charts.py`).
A language model writes only the commentary (`whitepaper/prose.py`): the
abstract, the findings, the notes about the systems and about the queries
worth a look. It gets a digest of the results and the install part of the
logs, and its answer is checked before it is used: every figure it cites has
to be in the digest, the version of a system has to quote a line of its log,
and the systems and queries it names have to exist. What fails goes back to
the model, up to three rounds; then the build fails. `commentary.json` keeps
the accepted commentary, `--commentary <file>` renders the documents again
with it (after the same check), and `--no-commentary` makes them without a
model.

Then the model proofreads the documents as a reader gets them
(`whitepaper/proofread.py`): the commentary is written from the figures, and
the rest of the text is composed by the program, so nobody has seen the
finished pages. It gets the text of the report and of the slides, block by
block, and returns a new text for the paragraphs and the list items that
need one: a garbled or clumsy sentence, a repetition, a bullet that is too
long for a slide. A correction is made of what its block has. Every figure,
id, name and unit of it must be in the block, written the same, and so must
every word, apart from the words that join the others ("and", "of", "is");
its characters are the ones of the block or plain ASCII; it has no markup
and no link. So it can leave words out and put them in another order, and
it cannot bring anything in. The model is told what was refused and answers
again, up to three times; a correction that is still refused leaves the
text as it was. What these checks cannot tell is whether a sentence that is
made of the same words still means the same: that is the judgment of the
model, as the commentary is. The headings, the tables, the charts, the SQL,
the quoted lines of the logs, the captions and the disclosure cannot be
corrected at all, and the title is computed: a storage that all the systems
share is said once ("ClickHouse, DuckDB, Trino, and Presto on Iceberg on
c6a.4xlarge"). `proofreading.json` keeps the corrections,
`--proofreading <file>` applies them again (after the same checks, and only
to the blocks that still read as they did), and `--no-proofreading` leaves
the pass out.

```bash
pip install weasyprint    # for the PDF; it needs Pango
random/whitepaper/build.py random/results/YYYYMMDD/<group>.json --output whitepaper
```

The workflow runs every hour, after the collector. A group is finished when
every machine of it has sent a result or a log, or 28 hours after the launch.
The three documents are the artifacts of the run, not archived, so each one
downloads as it is; the two HTML documents are also posted to pastila.nl, with
the links in the job summary. The whitepaper is written once for a state of
the results of a group: an artifact named after the group and the fingerprint
of its results marks it, so a later attempt of a system makes a new
whitepaper, and a build that fails is tried three times and then left
(`whitepaper/find-groups.sh`). To write the whitepaper of a group again, run
the workflow with the group id.

The results come from the sink, which accepts rows from anyone, and the
documents are published, so nothing of a group is trusted:

- The workflow writes by itself only about a group that this repository
  launched: the launcher workflow leaves an artifact named
  `random-group-<group>`, and a group without it (one launched from a
  checkout, or one that exists only as rows in the sink) gets a whitepaper
  only when somebody runs the workflow with its id. The record proves the
  launch, not the results: they are rows of the same sink, they are not
  signed, and a row that somebody else added for a launched group is taken
  like the row of a machine. Every such row is a new state of the results,
  so a group gets five whitepapers by itself and more only by its id.
- The group file is checked before anything is made of it
  (`whitepaper/check.py`): the documents are built from a copy that has the
  fields they use only, each of its type and form - numbers are numbers, the
  identifiers, hashes and names have their form, the SQL and the
  descriptions are limited in length and have no control characters. A file
  that fails the check gets no whitepaper, and a warning on the page of the
  run. The texts that the machines sent (the errors of the systems, the
  beginning of a wrong output) are not a reason to refuse a file: the color
  codes are removed from them, a control character is replaced, a long text
  is cut. All the texts are escaped where they are shown.
- The key of the model provider is given only to the step that asks the
  model. The step that renders the documents has no secrets, and the PDF
  renderer may fetch nothing: neither a file of the runner nor a URL.

The documents embed subsets of Source Sans 3 and Source Code Pro (SIL Open
Font License, see `whitepaper/fonts/README.md`).

## Production and Challenger requirements

The benchmark is meant to find immature systems, so it is not adjusted to the
limits of any of them: the data has the layout of the original files at a larger
scale, and the queries are portable SQL. A failure is a result. Two
requirements of the Production category of ClickBench (see "System Categories"
in the main README) are about changed queries, and the report checks them for
every system and machine type (`lib/production.py`):

- "changing benchmark queries does not lead to crashes or deadlocks": the
  system was not restarted during the run, no execution lost the server (a lost
  connection, a crash), and no execution ran into the query timeout. A system
  of the group without a result (it failed to install, load or run) fails too.
- "changing benchmark queries does not widen the performance gap to the
  baseline by more than two times compared to ClickHouse": the gap on the
  random queries is the geometric mean over the queries of
  `(0.01 + average) / (0.01 + average of ClickHouse)`, failures counting as in
  the geomean; the gap on the standard queries is the same ratio of the hot
  runs (the best of the second and third) of the latest results of the same
  directory and of `clickhouse` in the main benchmark on the same machine type.
  The widening is their ratio; more than 2 fails.

The Challenger requirement, "changing benchmark queries or data does not lead
to crashes and does not widen the performance gap to the baseline by more than ten
times compared to ClickHouse", is checked the same way, without the timeouts and
with a widening of at most 10. The report shows the level of every system: the
highest category whose requirements it passes (production, challenger or
enthusiast).

The gaps are measured to the `clickhouse` entry of the group. A group without
it is compared with its only other entry of ClickHouse, if it has exactly one:
a group of Iceberg entries with `clickhouse-iceberg`, on the random queries and
on the standard ones. Without a gap to compare (no such entry in the group, no
result of it, no result in the main benchmark on the machine type) the widening
is not measured. That is not a failed requirement: a system that did not crash
has no level then ("not assessed"), and it is not marked for demotion.

A system in a higher category than its level is marked for demotion in the report;
the category itself is changed in its `template.json`, as for the other
requirements.

## Stored results

Every group is saved in the repository as one file,
`results/YYYYMMDD/<group>.json` (the day the group was launched; several groups
can run on a day). It holds the parameters of the group, the queries with
their SQL, features and descriptions, and for every system and machine the
translations, the load time, the data size, the total and penalized time, the
geomean, the reference times and every run of every query (status, start,
time, the time reported by the system, the error, and the beginning of the
output of a wrong result). The queries also have their adaptation for
ClickHouse, the reference. A system without a result on a machine is listed
with its translations and with the error from the log of that machine, or as
`pending` while the machine has sent neither a result nor a log. `machines`
has the machine types of the group and `launch_url` the workflow run that
launched it. `production` has the verdicts of the Production requirements for
every system and machine type; the `level` of a verdict is `null` when it is
not assessed.

`lib/payload.py restore <results file> <system> <dir>` writes the queries and
the translations of a system back from this file, in the form that
`lib/run-system.sh` takes, so a run can be repeated after the group is gone
from the sink.

The workflow **Collect the randomized benchmark results** runs every hour. It
writes again the files of the groups with new results or logs in the sink
(`collect-results.py`) and publishes them with a pull request that is merged
(`collect-new-results.sh`), as the collector of JSONBench does. A group with
a row in the sink that is not what a machine sends is left as it is stored,
with a warning on the page of the run; the other groups are collected.

## Adding a system

Only reasonably mature systems take part. A system can take part if:

- it loads one of the generated formats: its `benchmark.sh` sets
  `BENCH_DOWNLOAD_SCRIPT` to `download-hits-parquet-partitioned`,
  `download-hits-parquet-single`, `download-hits-tsv`, or `download-hits-csv`
  (not a remote source),
- its `./query` prints the whole result, all rows and full values,
- several `./query` can run at once,
- its `./load` doesn't check for the exact row count of the original dataset.

`random/systems/<system>/` adapts a system without changing its main entry:

- any file except the ones below is copied over the system's directory on the
  machine; for example, `duckdb*/query` prints CSV (the default mode shows at
  most 40 rows) and opens the database read-only, so that queries can run
  concurrently,
- `config`: `TRANSLATE=yes|no` overrides the choice of translation, and
  `QUERY_SUFFIX` is appended to every query: ClickHouse uses it for the
  settings of the standard semantics (`join_use_nulls` and others);
  `QUERY_TABLE='<name>'` makes the queries that the model does not translate
  read the table under another name than `hits`: `clickhouse-iceberg` keeps it
  in a catalog, as ``lake.`clickbench.hits` ``,
- `notes.md`: notes for the translator,
- `docs`: URLs of the documentation of the system's language, for the
  translator.

## Timings and costs

On this kind of hardware, the obfuscator makes about 35,000 rows per second
per core. A billion rows takes about 35 minutes on 16 vCPUs. The machines
have a 2 TB gp3 volume: the TSV of a billion
rows is about 750 GB. The reference takes a few minutes to load and runs every
query once. The launcher spends about 10 to 20 minutes on generating and
validating the queries.

## Models of the obfuscator

`models/<version>/model.bin.zst` is the model of `clickhouse-obfuscator` for
that ClickHouse release (the file format depends on the version). The launcher
pins the version of the newest model, so the machines don't train. For a new
version, run `RANDOM_CLICKHOUSE_VERSION=<version> RANDOM_CLICKHOUSE=<its binary>
lib/train-model.sh <work dir>` and commit the result. Without a model for the
pinned version, every machine trains its own on the same sample, which gives
the same model and takes a few minutes. The file holds the uncompressed model
compressed with `zstd -9` (the obfuscator itself saves it with ZSTD level 1),
about 30 MB for 2 million rows. Its integers are native little-endian, the same
on x86_64 and aarch64.

## Testing locally

Every part runs locally: `lib/generate-data.sh` and `lib/make-format.sh` with
a small `RANDOM_ROWS` and `RANDOM_SOURCE_FILES`, `generate-queries.py` with
`RANDOM_LLM_BACKEND=claude-cli` on a sample database made by
`lib/reference.py load`, and `lib/run-system.sh` with `RANDOM_SYSTEMS_DIR`
pointing to test systems and `RANDOM_CLICKHOUSE` to a ClickHouse binary.
