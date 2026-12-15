# ClickBench timeseries results

The benchmark records ingest throughput, stored bytes, query latency, query
errors, and returned values for each adapter.

## Result layout

Git tracks one result file per adapter, size, date, and machine:

`<adapter>/results/<size>/<YYYYMMDD>/<machine>.json`

Size, step, run mode, and machine allocation live in
`sizes/<size>/config.json`. Collection rejects a JSON file whose machine
label does not match that config.

The interactive board is published at
<https://benchmark.clickhouse.com/timeseries/>. The "Build the website"
workflow rebuilds its data (`sizes.json` and `<size>/dashboard.json`, next to
`index.html`) hourly with `python3 lib/site_build.py --root . --out .`.

To preview it locally without touching the published data:

```bash
python3 lib/site_build.py --root . --out site-dist
python3 -m http.server --directory site-dist 8080
```

`tools/build-site.sh` runs the same build.
Open `http://127.0.0.1:8080/`. Opening files through `file://` does not load
JSON.

Each size has a separate board. Results from different sizes do not mix.

## Query latency

Single-host adapters run each query three times. The first run is cold. Warm
latency is the lower latency from runs two and three.

Before each query, the adapter stops its complete process topology, syncs the
filesystem, drops host caches, restarts the topology over settled data, checks
health, and drops host caches again. The result records each lifecycle step.
A failed stop, cache drop, restart, or health check invalidates the run.

Global query rules are in [FAIRNESS.md](FAIRNESS.md). Adapter-specific settle,
cache, and topology details are in each adapter README.

## Relative score

The board ranks systems by cold relative time:

1. Find the fastest successful system for each query.
2. For a successful result, calculate
   `ratio = (10ms + latency) / (10ms + fastest latency)`.
3. For an error or missing result, substitute twice the larger of 300 seconds
   and that system's slowest successful query.
4. Calculate the geometric mean of all query ratios.

Lower is better. A score of `1.0` means the system was fastest on every query.
Errors remain in the score through the penalty.

The board also reports absolute cold and warm geometric means over queries
that all compared systems answered. These values are diagnostic and do not
set rank.

## Run-to-run comparisons

`lib/run_diff.py` (and the run-comparison view built by `lib/run_compare.py`)
diff a run against the same system's previous run. Runs are only diffed against
an earlier run measured under the **same time posture**. The dataset window is
fixed in early 2024, and a run is measured either by time-traveling the machine
clock onto that window (`BENCH_TIME_SHIFT_S=0`, recorded as `time_travel: true`)
or by shifting the data forward to about "now" on a real clock. Recents-table
routing and the cold-read environment differ between the two, so a cross-posture
latency diff is not like-for-like. Each result records its posture (`time_travel`,
falling back to `time_shift_s` for older results); a change of posture is
reported as "not comparable" instead of as a regression. Time travel is the
canonical posture for the single-host boards.

## Returned-value checks

The benchmark checks whether each system returns the same series and values.
Prometheus is the reference.

For every query response, the runner canonicalizes labels, timestamps, and
values, then records a fingerprint. The comparison output distinguishes:

- exact match
- accepted difference caused by documented query-language semantics
- unexpected difference
- query error

This check prevents a short latency from receiving credit when a system
returns fewer series, fewer points, or different values. Each adapter README
documents known semantic differences.

## Compare systems

Print a JSON comparison of one target against every other system:

```bash
python3 lib/target_compare.py --root . --target clickhouse
```

The command reports cold and warm slowdown ratios plus overall and per-class
geometric means. It does not write files.

## Compare two runs

`lib/run_diff.py --root .` prints a comparison of each newest result against
the nearest earlier result for the same adapter, size, and machine. It reports
query latency, query errors, suite membership, ingest throughput, and storage
changes. It also lists each query and cache posture whose latency dropped by
at least 20 percent, or states that none did. Use `--improvement-threshold` to
change that ratio.

For the interactive comparison page, create a comparison JSON:

```bash
python3 lib/run_compare.py \
  --previous <old.json> \
  --current <new.json> \
  --system <adapter> \
  --machine <machine> \
  --output <comparison.json>
```

Copy `compare.html`, `compare.js`, and `styles.css` next to
that JSON. Open the page with
`#data=<comparison.json>&metric=<cold|warm>&theme=<light|dark>`.
