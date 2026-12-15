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
is skipped. It then runs `tools/bump-adapter-pins.py`, which raises each
non-ClickHouse adapter's `BENCH_*_VERSION` pin in `benchmark.sh` to the version
that result recorded, so the pin and the board do not drift apart. A pin only
moves up, an incomplete result never moves one, and a version with anything
but letters, digits, `.`, `_` and `-` is skipped, since the sink accepts rows
from anyone. A file with a string that `validate-results.py` would refuse is skipped
(`tools/check-result-text.py`): that workflow does not run on a pull request
opened with `GITHUB_TOKEN`. If any matching files changed, the job commits to
the branch `auto-results/timeseries` and opens one rolling pull request.
Merging is left to a maintainer: nothing proves that a row of the sink comes
from a real run, so a forged but well-formed result, or a pin raised to a
version that does not exist, is caught only by the review. It reads the sink with the public
passwordless `sink` user, which has SELECT on `sink.clockbench`. No secrets are
needed.

The same can be done manually:

```bash
CONNECTION_PARAMS='--user <user> --password *** --host play.clickhouse.com --secure' \
    tools/fetch-run-results.sh          # writes <system>/results/<size>/<date>/<machine>.json
git add -- */results/*.json && git commit
```

Build the UI locally with `python3 lib/site_build.py --root . --out site-dist`.

Each sink row is the run's result JSON plus `kind: "clockbench"` and `path:` (its
repo-relative destination); logs are sent as separate rows for diagnostics.
clockbench rows go to their own table, `sink.clockbench`, so they never interfere
with ClickBench's `sink.data`. The public passwordless `sink` user has both
INSERT (used by the machines) and SELECT (used by the collector) on it — same
sink server as ClickBench, ask its maintainers.

## Setup

1. The launcher workflows assume ClickBench's IAM role `ClickBenchLauncher`
   (account 264113785604, region us-east-1), which trusts GitHub OIDC tokens
   of this repository (`repo:ClickHouse/ClickBench:*`). Its permissions
   policy needs `ec2:RunInstances`, `ec2:CreateTags`, `ec2:DescribeImages`,
   and `ec2:DescribeInstanceTypes`.

2. The repository is public, so the machines clone it without credentials.

3. The `sink.clockbench` table on the sink server, mirroring ClickBench's
   `sink.data` (see its `prepare-database.sql`), with the public `sink` user
   granted INSERT on it:

   ```sql
   CREATE TABLE sink.clockbench
   (
       time DateTime MATERIALIZED now(),
       content String,
       CONSTRAINT length CHECK length(content) < 1024 * 1024
   )
   ENGINE = ReplicatedMergeTree('/clickhouse/tables/sink/clockbench/{shard}', '{replica}') ORDER BY (time);

   GRANT INSERT ON sink.clockbench TO sink;
   ```

4. Enough on-demand vCPU and EBS (gp3) quota in the region: every machine gets
   the gp3 root volume of its size profile (`volume_gib`, `iops`, and
   `throughput_mibps` in `sizes/<size>/config.json`, from 100 GiB at S to
   6144 GiB at XXL, provisioned to the instance type's advertised EBS maximum
   because the ingest and cold reads are disk-bound), and a full-league L run
   occupies its machine for up to two days. `run-benchmark.sh` waits and
   retries while quota or capacity is exhausted, but only within the job's
   55-minute limit; machines that could not be launched by then are reported
   as failed.

5. For the collector: the public passwordless `sink` user needs
   `SELECT ON sink.clockbench` in addition to INSERT. play.clickhouse.com is
   geo-routed DNS and GitHub-hosted runners live in US regions, so both
   grants must exist on the US replica (grants are per-host, not
   replicated). Check what the runners see by impersonating a us-east-1
   client:

   ```bash
   dig +short play.clickhouse.com @8.8.8.8 +subnet=3.208.0.0/13
   curl -sS --resolve play.clickhouse.com:443:<that-ip> \
       'https://play.clickhouse.com/?user=sink&query=SELECT+count()+FROM+sink.clockbench'
   ```

6. Cost gating: `timeseries-benchmark-manual.yml` is `workflow_dispatch`-only, so a
   launch always requires a maintainer clicking Run. If PR-triggered runs
   are added later, gate them behind an environment with required reviewers
   as ClickBench's `benchmark-approval` does.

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

## Automatic other-adapter scheduler

`timeseries-benchmark-automatic-etc.yml` compares each non-ClickHouse adapter result
for a selected size with the latest stable upstream release. A pair is
stale when that release is newer than the `version` field on the newest
complete board JSON (product prefix stripped). Thanos also compares the
ingest Prometheus version in `topology.ingest`. The workflow then
dispatches `timeseries-benchmark-manual.yml` once per stale pair, passing
`adapter_versions` so the VM exports the target `BENCH_*_VERSION` values
instead of the pins in `benchmark.sh`.

The workflow runs at 00:00 UTC each Tuesday. A scheduled run has no
inputs, so both product and size fall back to `ALL`. That covers every
non-ClickHouse product for sizes `S` through `XXL`. It does not launch
ClickHouse adapters.

A manual run can keep those defaults, or set `product` to one name so the
planner only considers that product across the selected sizes. The product
input is `ALL`, `prometheus`, `thanos`, `victoriametrics`, `mimir`,
`cortex`, or `elasticsearch`. `prometheus` also covers `thanos` and
`thanos-query-frontend`, because those adapters pin Prometheus as ingest.
`thanos` covers only the two Thanos adapters. `victoriametrics` covers
`victoriametrics-single` and `victoriametrics-cluster`. The size input is
`ALL`, `S`, `M`, `L`, `XL`, or `XXL`. Both defaults are `ALL`. The planner
still dispatches one `timeseries-benchmark-manual` run per stale adapter and size.

A stale pair is held back while a `timeseries-benchmark-manual` run already covers it,
using the same inflight window as the ClickHouse scheduler (`timeout_s`
plus one hour).

A manual run can set `force` to `true`. That dispatches every selected
pair even when the board already matches the target version, or when a
matching `timeseries-benchmark-manual` run is already in flight. Discovery and
`adapter_versions` still use `max(pin, latest stable)`, so a newer
release is still selected when one exists. Scheduled Tuesday runs do not
pass `force`. A forced planner run uses a unique concurrency group so it
is not queued behind another `timeseries-benchmark-automatic-etc` run.

The scheduler never downgrades a pin: the dispatched version is the greater
of the pin in `benchmark.sh` and the discovered latest release.

Discovery reads `repos/<owner>/<repo>/releases` and takes the highest stable
version, not the `releases/latest` endpoint. That endpoint answers with the
most recent release across every maintenance line, so for
`elastic/elasticsearch` it returns 9.4.6 while 9.5.2 is current, and for a
project that publishes several lines in one minute the answer depends on
publication order. Drafts and prereleases are dropped, both by the GitHub flag
and by the tag text, because a tag such as `3.2.0-rc.0` would otherwise
outrank the `3.2.0` release it precedes.

Every adapter resolves from GitHub releases, including elasticsearch. The
Elastic artifacts API is not used: it lists staged builds whose packages exist
only on `staging.elastic.co`, so a run dispatched against one of them fails
when `benchmark.sh` downloads from `artifacts.elastic.co`.

After a dispatched run lands, `timeseries-collect-results.yml` raises the pin in
`benchmark.sh` to the version that ran, so a later manual `./run.sh` uses the
same release as the board.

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
