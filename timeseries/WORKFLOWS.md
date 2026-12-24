# Benchmark automation

The timeseries workflows live in ClickBench's
[`.github/workflows/`](../.github/workflows) as `timeseries-*.yml` and run
their steps inside `timeseries/`.

`timeseries-benchmark-manual.yml` launches benchmark machines on AWS, following the
[ClickBench automation](../.github/workflows/README.md):
the GitHub-hosted runner is used only to launch — it assumes a federated IAM
role and runs `run-benchmark.sh`, which starts a self-terminating EC2 machine.
The machine clones ClickBench, runs `timeseries/run.sh` over the requested systems
under cloud-init (see `cloud-init.sh.in`), sends every per-system result JSON
and its log to the results sink at play.clickhouse.com, and shuts down.

The workflow supports the single-host profiles from `S` through `XXL`.

One difference from ClickBench: there, every (system, machine type) pair gets
its own VM; here one VM per machine type runs the whole requested system list
sequentially, because a system's timed window must own the entire machine
(see [FAIRNESS.md](FAIRNESS.md)).

Collecting the results back into the tree is automated. `timeseries-collect-results.yml`
runs hourly and on dispatch. It executes `tools/collect-new-results.sh` to fetch
the new sink rows (`tools/fetch-run-results.sh`) and check each JSON against
`sizes/<size>/config.json`. A file whose machine label does not match that size
is skipped. A file with a string that `validate-results.py` would refuse is skipped
(`tools/check-result-text.py`): that workflow does not run on a pull request
opened with `GITHUB_TOKEN`.

The accepted files are published in two pull requests. ClickHouse results,
which passed the binary provenance check, go to the branch
`auto-results/timeseries-clickhouse`, and the collector merges that pull
request right away. All other results go to the branch
`auto-results/timeseries` in one rolling pull request that a maintainer merges
or closes: nothing proves that a row of the sink comes from a real run, so a
forged but well-formed result is caught only by the review. While that pull request is open, each run
commits its new results on top of the branch, so nothing drops out of it as
its sink rows age; once it is merged or closed, the next one starts from
`main`. The results of a run launched for a pull request are committed to that
pull request instead. A run with nothing new pushes nothing. It reads the sink with the public
passwordless `sink` user, which has SELECT on `sink.data`. No secrets are
needed.

The same can be done manually:

```bash
CONNECTION_PARAMS='--user <user> --password *** --host play.clickhouse.com --secure' \
    tools/fetch-run-results.sh          # writes <system>/results/<size>/<date>/<machine>.json
git add -- */results/*.json && git commit
```

Build the UI locally with `python3 lib/site_build.py --root . --out site-dist`.

Each sink row is the run's result JSON plus `kind: "timeseries-benchmark"` and
`path:` (its repo-relative destination), in `sink.data`, the table of the other
ClickBench benchmarks (see `prepare-database.sql` at the root of the
repository); the progress traces and the logs are sent as separate plain-text
rows for diagnostics. The public passwordless `sink` user has both INSERT (used
by the machines) and SELECT (used by the collector) on it.

## Setup

1. The launcher workflows assume ClickBench's IAM role `ClickBenchLauncher`
   (account 264113785604, region us-east-1), which trusts GitHub OIDC tokens
   of this repository (`repo:ClickHouse/ClickBench:*`). Its permissions
   policy needs `ec2:RunInstances`, `ec2:CreateTags`, `ec2:DescribeImages`,
   and `ec2:DescribeInstanceTypes`.

2. The repository is public, so the machines clone it without credentials.

3. Enough on-demand vCPU and EBS (gp3) quota in the region: every machine gets
   the gp3 root volume of its size profile (`volume_gib`, `iops`, and
   `throughput_mibps` in `sizes/<size>/config.json`, from 100 GiB at S to
   6144 GiB at XXL, provisioned to the instance type's advertised EBS maximum
   because the ingest and cold reads are disk-bound), and a full-league L run
   occupies its machine for up to two days. `run-benchmark.sh` waits and
   retries while quota or capacity is exhausted, but only within the job's
   55-minute limit; machines that could not be launched by then are reported
   as failed.

4. Cost gating: `timeseries-benchmark-manual.yml` is `workflow_dispatch`-only, so a
   launch always requires a maintainer clicking Run. The runs of pull
   requests (`benchmark-pr.yml`) wait for a reviewer of the
   `benchmark-approval` environment.

## Automatic ClickHouse scheduler

`timeseries-benchmark-automatic-clickhouse.yml` compares each ClickHouse adapter result for a
selected size with the current downloadable master binary. It searches
merged `ClickHouse/ClickHouse` pull requests with `label:comp-promql`.
A pair is stale when a PR merge commit is an ancestor of that binary's
`GIT_HASH` and is not an ancestor of the pair's last checked-in
`git_hash`. The workflow then dispatches `timeseries-benchmark-manual.yml` once per
stale pair.

The workflow runs at 00:00 UTC each Tuesday and Saturday. Scheduled runs
select `ALL`, which covers both ClickHouse adapters for sizes `S` through
`XXL`. The planner dispatches only stale pairs.

The size input is `S`, `M`, `L`, `XL`, `XXL`, or `ALL`. The default is `S`.
Manual runs use the selected input. `ALL` covers the single-host sizes.

Detection inspects:

```text
https://builds.clickhouse.com/master/amd64/clickhouse
```

The launched VM downloads master for its own architecture:

```text
https://builds.clickhouse.com/master/aarch64/clickhouse
https://builds.clickhouse.com/master/amd64/clickhouse
```

The planner reads the amd64 object. The GitHub runner can execute that
binary. The two objects can be published at different times. The ClickHouse
adapters record `GIT_HASH` from the binary they ran. That value is the
checkpoint for later scheduler runs.

Existing result files with `git_hash: null` are bootstrap-stale. When every
selected pair already contains the merged `comp-promql` pull requests in
the inspected binary, the workflow dispatches nothing.

A stale pair is held back while a `timeseries-benchmark-manual` run already covers it.
The planner reads the recent runs of that workflow and matches the run name
against the size and the adapter. The run must start after every missing
`comp-promql` pull request merged. It must also be queued or running, or start
inside the size `timeout_s` plus one hour for the hourly collector. A machine
cannot outlive its own timeout. The extra hour covers the delay before the
result reaches the board. Without this guard, a pair stays stale until its
result is committed. Every scheduler run in that window would launch another
machine for the same pair.

`--inflight-window-hours` overrides the window. `--no-inflight-guard` turns
the check off. The planner fails when a matching run or missing pull request
has an invalid timestamp.

A manual run can set `force` to `true`. That dispatches every selected
pair even when the board already matches the inspected master `GIT_HASH`,
or when a matching `timeseries-benchmark-manual` run is already in flight. The
planner still inspects the current downloadable master binary, so a newer
master hash is still the target when one exists. Scheduled Tuesday and
Saturday runs do not pass `force`. A forced planner run uses a unique
concurrency group so it is not queued behind another
`timeseries-benchmark-automatic-clickhouse` run.

The scheduler passes `size` and `systems`. Machine and disk settings stay
on the size profile.

## Version upgrades of the other systems

`timeseries-version-upgrades.yml` runs `tools/open-version-upgrades.py` at 00:00
UTC each Tuesday. For each product it compares the `BENCH_*_VERSION` pins in
`benchmark.sh` with the highest stable upstream release, and opens a pull
request that raises the pins when they are behind. A manual run can choose one
product, or only report what it would open.

From there it is a pull request like any other:

1. `benchmark-pr.yml` finds the changed systems and waits for an approval. Then
   it launches one machine per system and size, on every size from `S` to `XXL`.
   `timeseries-size:<size>` labels choose other sizes; adding one relaunches.
2. `timeseries-collect-results.yml` commits each result to the pull request
   within about an hour of its arrival (`tools/collect-pr-results.sh`), and
   comments on the runs that failed, with a link to the log.
3. A maintainer merges. Nothing retries a missing size after that, so merge when
   all the results are in or the gap is accepted. A result that arrives after
   the merge goes to the rolling pull request.

One pull request covers every pin of a product: the one of Prometheus also
raises the ingest Prometheus of Thanos. Products that share a pin file are
upgraded one at a time, since their runs would write the same result files, so
Thanos waits while a Prometheus upgrade is open and the other way round. An open
upgrade is not moved to a newer release; the next one is proposed after it is
merged or closed. A release whose pull request was closed without merging is not
proposed again: reopen it, or raise the pin by hand.

The version comes from `repos/<owner>/<repo>/releases`, not from the
`releases/latest` endpoint, which returns the most recent release of any
maintenance line (9.5.9 of Elasticsearch after 9.6.0). Drafts, prereleases and
tags that are not a plain version number are dropped.

## Launching without the workflow

`run-benchmark.sh` works from any shell with AWS credentials for the account
(the workflow's role is assumable only from this repository's workflow runs):

```bash
machine=c8g.metal-24xl systems="clickhouse victoriametrics-single" \
    size=L timeout=86400 ./run-benchmark.sh
```

Knobs (env): `machine`, `systems` (empty: the full league), `size`, `days`,
`repo`, `branch`, `timeout` (seconds for the whole run.sh), `volume` (GiB),
`iops`, `throughput` (MiB/s), `adapter_versions` (comma-separated
`BENCH_*_VERSION=value` assignments; empty: pins in `benchmark.sh`),
`clone_token` (optional token for cloning a private fork; empty:
unauthenticated clone).

Empty `timeout` uses `timeout_s` from `sizes/<size>/config.json` when
`systems` is empty or includes `elasticsearch`. Other system subsets use
172800. Set `timeout` to override that default for one launch.

`volume`, `iops`, and `throughput` default to the size profile in
`sizes/<size>/config.json`. Set them only to override that profile for one
launch; a lasting change belongs in the config file.
