#!/bin/bash -e

# Fetch benchmark results that EC2 runs sent to the sink database (rows in
# sink.data with kind = "timeseries-benchmark", POSTed by cloud-init.sh.in) and write each
# one back to its repo-relative path (<system>/results/<size>/<date>/<machine>.json),
# newest row per path. Rows of any other kind, and paths outside
# <system>/results/, are ignored.
#
#   CONNECTION_PARAMS='--user <user> --password *** --host play.clickhouse.com --secure' \
#       tools/fetch-run-results.sh
#
# The public passwordless `sink` user has SELECT on sink.data:
#   CONNECTION_PARAMS='--user sink --host play.clickhouse.com --secure'
#
# SINCE_HOURS bounds the scan (default 168 = the last week).
# PR takes the runs launched for that pull request; by default only the runs that
# were launched for none are taken.
# SYSTEMS_ROOT is the timeseries/ directory that has the systems, if not this one.
# RESULT_PATH fetches only one exact result path when set.

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
CH() { clickhouse-client ${CONNECTION_PARAMS} "$@"; }

SINCE_HOURS="${SINCE_HOURS:-168}"
[[ "$SINCE_HOURS" =~ ^[0-9]+$ ]] || { echo "SINCE_HOURS must be a number of hours" >&2; exit 1; }
RESULT_PATH="${RESULT_PATH:-}"
PR="${PR:-}"
[[ "$PR" =~ ^[0-9]*$ ]] || { echo "PR must be a number" >&2; exit 1; }
SYSTEMS_ROOT="${SYSTEMS_ROOT:-$ROOT}"
PATH_RE='^[A-Za-z0-9_-]+/results/[A-Za-z0-9_.-]+/[0-9]{8}/[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*\.json$'

if [ -n "$RESULT_PATH" ]; then
    [[ "$RESULT_PATH" =~ $PATH_RE ]] || {
        echo "RESULT_PATH is not a valid per-system result path: $RESULT_PATH" >&2
        exit 1
    }
    PATHS=("$RESULT_PATH")
else
    mapfile -t PATHS < <(CH --query "
        SELECT DISTINCT JSONExtractString(content, 'path') AS p
        FROM sink.data
        WHERE JSONExtractString(content, 'kind') = 'timeseries-benchmark' AND p != ''
          AND JSONExtractString(content, 'clickbench_pr') = '${PR}'
          AND time >= now() - INTERVAL ${SINCE_HOURS} HOUR
        ORDER BY p
        FORMAT TSV")
fi

echo "found ${#PATHS[@]} result path(s) in the sink (last ${SINCE_HOURS}h)" >&2
mkdir -p tmp
found=0
for p in "${PATHS[@]}"; do
    [ -z "$p" ] && continue
    # The sink user is world-writable, so the recorded path is untrusted:
    # accept only the exact per-system result shape (no '..', no leading '/',
    # no dotfiles, nothing outside <system>/results/).
    if ! [[ "$p" =~ $PATH_RE ]]; then
        echo "  SKIP $p: not a per-system result path" >&2
        continue
    fi
    if [ ! -f "${SYSTEMS_ROOT}/${p%%/*}/benchmark.sh" ]; then
        echo "  SKIP $p: unknown system '${p%%/*}'" >&2
        continue
    fi
    # argMax over time keeps the most recent run for this path.
    CH --query "
        SELECT argMax(content, time) FROM sink.data
        WHERE JSONExtractString(content, 'kind') = 'timeseries-benchmark'
          AND JSONExtractString(content, 'path') = '${p}'
          AND JSONExtractString(content, 'clickbench_pr') = '${PR}'
          AND time >= now() - INTERVAL ${SINCE_HOURS} HOUR
        FORMAT TSVRaw" > tmp/sink-content.json
    # A run that died mid-query still POSTs a record; require the query block.
    if ! jq -e '(.backend // "") != "" and (.queries | length) > 0' tmp/sink-content.json >/dev/null 2>&1; then
        echo "  SKIP $p: incomplete record (no backend/queries)" >&2
        continue
    fi
    mkdir -p "$(dirname "$p")"
    # Drop the transport-only keys added by cloud-init.sh.in before writing,
    # so fetched files look like locally produced ones.
    jq -S 'del(.kind, .path, .clickbench_pr)' tmp/sink-content.json > "$p"
    echo "  $p" >&2
    found=1
done

if [ -n "$RESULT_PATH" ] && [ "$found" -eq 0 ]; then
    echo "No complete result found for $RESULT_PATH in the last ${SINCE_HOURS} hours." >&2
    exit 1
fi
