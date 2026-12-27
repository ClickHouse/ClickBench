# ZillionEngine

ZillionEngine is a columnar engine for analytical SQL and spreadsheet calculations. `gridz` is its command line: `gridz convert`
writes a data file into a book (`.gridz`, one file), `gridz sql` answers a query over it. This entry runs those two
commands. The spreadsheet app Gridzillion is built on the same engine, so some addresses and folders carry that name.
The program is closed source; its licence for this use is `LICENSE-BENCHMARKING.md`. The scripts are MIT.

There is no server. **Every try of every query is a new process**, so nothing is kept in memory from one try to the next.

Query numbers below count from 1, as the lines of `queries.sql`.

## Scripts

- `install` downloads one release (one archive for x86_64, one for aarch64) from a fixed address and compares it with the
  SHA-256 written in the script. There is no way to give it another address. It puts `gridz` and `gridz-worker` (the
  program that reads Parquet files, started by `gridz convert`) into `/usr/local/bin`, and writes the public evaluation
  key, without which the free edition stops at 1,048,576 rows a sheet or 10,000,000 filled cells a workbook and uses one
  processor. The key is for data and SQL: a file with formulas is refused. It works for 366 days and only with the release
  that `install` names; a run after that needs a newer version of this entry, with a new key. The x86_64 build needs
  glibc 2.39 or newer (Ubuntu 24.04), the aarch64 build 2.28; `install` checks it.
  `gridz-worker` contains folder names of the machine that built it (`/home/ubuntu/...`): its source files' names, for error
  messages and debugging. Rewriting them made the load slower, so they stayed.
- `load` runs `gridz convert hits.parquet hits.gridz` and declares four columns as dates: `hits.parquet` stores
  `EventDate` as a number of days and `EventTime`, `ClientEventTime`, `LocalEventTime` as numbers of seconds. That is all
  the schema there is. No index, sort order or other hint is given.
- `query` runs `gridz sql hits.gridz "<query>"` and prints the whole result.
- `start` and `stop` do nothing. `check` runs `gridz --version`.
- `data-size` counts every file that `load` leaves.
- `queries.sql` differs from ClickHouse's in one word: `STRLEN` for the length in bytes, in queries 28 and 29.

### What the time covers

`query` takes the wall clock before and after the whole `gridz` process. The time includes starting the program, opening
the book, the query itself, printing the last row and ending the process. The program's own timer isn't used. Because the
startup is inside, `template.json` sets `"query_time_includes_startup": "yes"`.

The concurrent test is switched off (`BENCH_CONCURRENT_DURATION=0`), as for the other entries that start a process for
every query.

## Settings

`tuned` is `no`. Threads and memory follow the machine. `query` sets one variable, `GRIDZ_NO_MEMO=1`. It makes
nothing faster: it forbids the program to take sums and counts from what the load stored, which it otherwise may do. (The
table's row count and each chunk's smallest and largest number stay in use, see below.)

## What the load stores

All of it is built from the data alone, inside the measured load time, and counted in the data size. The same rules hold
for every column; no column is chosen by its name.

| Stored | Used by the queries here? |
|---|---|
| The columns, in chunks of 4,096 rows: numbers packed, texts as numbers into one shared list of distinct texts | yes |
| A small dictionary in chunks with few distinct values: the values once, then a short code a row | yes, it is the encoding of the chunk |
| How many rows have each value of that dictionary | to see which values occur in the chunk, never to count |
| The row count of the table | yes: query 1 |
| Smallest and largest number of each chunk | yes: to skip chunks a `WHERE` can't match or an `ORDER BY .. LIMIT` can't need, and for `MIN` / `MAX` over a whole column of dates or numbers (query 7); and for the range of a whole-number column, by which a `GROUP BY` may lay out its groups. Very large whole numbers such as `UserID` are read row by row |
| How many numbers, texts and blanks each chunk holds | to know what kind of values a column has, never to count |
| Each chunk's sum of whole numbers | only whether there is one: then the chunk holds whole numbers alone, and that decides how a `SUM` is added up. The sum itself is never used |
| A summary of each column (count of each kind of value, smallest, largest, sum) | only which kinds of value occur in the column, as other systems know a column's type; its counts, smallest, largest and sum are never used for an answer |
| For columns of very large whole numbers: whether all of them survive being held as a floating-point number | yes, to choose how to read the column |
| An index over the distinct texts: which three-letter sequences occur in each 16 KiB of text | yes: queries 21 to 24 |

These sums, and the rest of the summary, are in the file because the same file also serves the spreadsheet application, which shows
totals and filters from them. No answer here is taken from them.

The three-letter index is built when the distinct texts of the table take at least 64 MiB and are 24 bytes long on average.
Each 16 KiB block of text has a filter of 16,384 bits. `LIKE '%google%'` reads only the blocks whose filter holds all of the
word's sequences, and then compares the texts themselves. A search for fewer than three letters doesn't use it. On a machine
with too little memory for it, `load` leaves it out, and `LIKE` reads all texts. The same goes for the smallest and largest
numbers of a column. The answers are the same.

## Caches

| Cache | What it keeps | Until |
|---|---|---|
| Between tries and between queries | nothing in the program; no query writes a file for a later one | - |
| The operating system's page cache | pages of `hits.gridz` | the driver clears it before each first try |

So the second and third try do all the work of the first one again. They are faster because the file is in the page cache.

### What the second try of queries 21 to 24 still does

Everything. No list of matching texts or rows is kept. Each try first notes which texts occur in the rows, asks the
three-letter index again, unpacks the text blocks that remain, compares the texts in them with the pattern, and then

- query 21 goes through `URL` again and counts the rows whose text matched;
- query 22 finds the matching rows, groups them by `SearchPhrase`, sorts, cuts to 10 and reads the smallest `URL` of those
  10 groups;
- query 23 does it for `Title`, asks the second pattern (`NOT LIKE`) of the rows found, and counts distinct `UserID` in the
  10 groups left;
- query 24 finds the matching rows, takes the 10 earliest by `EventTime` and reads all 105 columns for these 10.

## Why `COUNT(DISTINCT ...)` is fast (queries 5 and 6)

No distinct count is stored, for a chunk or for the column. Both are exact and computed in each try.

- **Query 6, `SearchPhrase`:** each distinct text of the table has a number. The program sets one bit for each number it
  meets and counts the bits at the end. In a chunk with a dictionary it takes the dictionary's values instead of the rows,
  since every value in there occurs in the chunk. 86,825,105 of the 99,997,497 rows are the empty phrase, so most chunks
  have few distinct values, and there is much less to do than one step a row.
- **Query 5, `UserID`:** these chunks have no dictionary. Every row is read. The threads first sort the numbers into parts,
  then each part goes through a hash table of its own, so no two threads work on the same one.

## Limits

- **Memory.** The program takes a share of the memory that is free. A query that needs more works in parts and writes to
  temporary files, which are gone when it ends. If that doesn't do, it ends with an error that names the memory.
- **Time.** A query has no time limit. If other programs hold the memory it needs, it waits up to 500 seconds for them.
- **Sizes that decide how a query runs** (how many groups fit a processor's cache, from which size it works in parts, when
  the index is built) follow from the machine and from the number of rows and distinct values. None depends on a column's
  name, a table's name or a query's text. The same program answers any other `SELECT` it knows.

## ClickBench and the engine

ClickBench was one of the workloads we measured while building the engine, so part of its speed on these queries comes from
that work. Some fast paths are chosen by the shape of a query, for example one text key, its rows counted, the ten largest
shown. They look at the shape of the query and the kind of its columns, and work for any table; a query of another shape
takes a more general path. The program looks for no column name, constant or query text of the benchmark.

Two things to know when judging `tuned: no`:

- **Stored sums and counts.** By default the program may answer from them. Our `query` script switches that off with
  `GRIDZ_NO_MEMO=1` (see Settings), for every query.
- **The 500 seconds under Limits.** This default was chosen with the limit of 600 seconds a query in `random/` in mind.
  `GRIDZ_WAIT_SECONDS` changes it; the scripts here don't set it.

## SQL

Our own engine plans and runs each query.
