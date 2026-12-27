# loup-duckdb

[The Loup port](https://github.com/code-craft-ai-company/loup-duckdb/tree/676a9dab5ea37ed3b300d1403774a0b7cea8e005)
has a SQL shell and a Parquet reader. The Linux x86-64 build fails before
producing the shell with the project's [pinned Loup Lite 1.36.1 release](https://github.com/code-craft-ai-company/loup-releases/releases/tag/v1.36.1).

Set `LOUP_HOME` to the extracted `loup-1.36.1-x86_64-unknown-linux-gnu`
directory and run the following from a writable checkout.

```sh
git clone https://github.com/code-craft-ai-company/loup-duckdb.git
cd loup-duckdb
git checkout 676a9dab5ea37ed3b300d1403774a0b7cea8e005
export LOUP_DUCKDB_SCRATCH="$PWD/build/scratch"
export LOUP_BUILD_LOCKS="$PWD/build/locks"
bash tools/build.sh
```

The first error is `error[E0001]: expected ')', found identifier` on the
[`instanceof` expression in table_scan.loup](https://github.com/code-craft-ai-company/loup-duckdb/blob/676a9dab5ea37ed3b300d1403774a0b7cea8e005/source/function/table/table_scan.loup#L169).
The earlier [shell revision](https://github.com/code-craft-ai-company/loup-duckdb/commit/a9d68994e183e04e6b3acafe3ce491decc8596fa)
failed at the same line.

The project also accepts a [development compiler](https://github.com/code-craft-ai-company/loup-duckdb/blob/676a9dab5ea37ed3b300d1403774a0b7cea8e005/tools/toolchain-main.txt)
at commit `be28d835aa97c070e9ae17ed2bf4ee1bae5b6160`. Its source repository
was unavailable publicly when checked on 2026-12-27. A public compiler that
builds the shell or a release binary would allow testing the Hits queries.
