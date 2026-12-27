# plan

[plan](https://github.com/daviszhen/plan) is an embedded Go database. Run `./benchmark.sh` on Linux x86-64 or ARM64.
`load` imports the headerless Hits CSV into a persistent database. `data-size`
includes the database and its write-ahead log.

The upstream `tester` program accepts arbitrary SQL through its `tpch1gddl`
and `tpch1g` subcommands. The wrapper uses one query slot and verifies the
success message before printing the result. The timer includes startup and
reading the result file. `BENCH_QUERY_TIMEOUT` defaults to 600 seconds.
