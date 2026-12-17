#!/bin/bash -e

# Collect new benchmark results from the sink database and publish them.
# Run hourly by .github/workflows/timeseries-collect-results.yml:
#
#   1. fetch the result rows that arrived in the last SINCE_HOURS hours into
#      <system>/results/<size>/<date>/<machine>.json (tools/fetch-run-results.sh),
#   2. skip a file whose machine label is on no board for its size,
#   3. skip a file with text that validate-results.py would refuse
#      (tools/check-result-text.py),
#   4. skip a ClickHouse result that a non-master binary produced
#      (tools/check-board-provenance.py),
#   5. raise each adapter's pin in benchmark.sh to the version its result
#      recorded (tools/bump-adapter-pins.py),
#   6. if new JSON files exist, commit to the branch auto-results/timeseries and open
#      (or update) one rolling pull request. Merging is left to a maintainer.
#
#   CONNECTION_PARAMS='--user <user> --password *** --host play.clickhouse.com --secure' \
#       tools/collect-new-results.sh
#
# DRY_RUN=1 does everything except pushing, opening and merging.

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

SINCE_HOURS="${SINCE_HOURS:-24}"
BRANCH="${BRANCH:-auto-results/timeseries}"
DRY_RUN="${DRY_RUN:-}"
BOT_NAME="github-actions[bot]"
BOT_EMAIL="41898282+github-actions[bot]@users.noreply.github.com"

note() {
    echo "$@"
    if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then echo "$@" >> "${GITHUB_STEP_SUMMARY}"; fi
}

# --- fetch --------------------------------------------------------------------

SINCE_HOURS="${SINCE_HOURS}" tools/fetch-run-results.sh

mapfile -t changed < <(git ls-files --others --modified --exclude-standard -- '*/results/*.json' | sort -u)
if [ "${#changed[@]}" -eq 0 ]; then
    note "No new results in the last ${SINCE_HOURS} hours."
    exit 0
fi
note "New result files:"
for f in "${changed[@]}"; do note "- \`$f\`"; done

# --- filter by machine label --------------------------------------------------

# A machine label that is on no board for its size belongs to a different
# round, so its file is left out of the pull request. One such file must not
# hold back the results that do belong.
mapfile -t verdicts < <(python3 - "${changed[@]}" <<'PY'
import os
import sys

sys.path.insert(0, os.getcwd())
from lib.compare import board_machines
from lib.scale_size import SIZE_ORDER, load_size_config

root = os.getcwd()
allowed = {}
for path in sys.argv[1:]:
    parts = path.split("/")
    if len(parts) != 5:
        print(f"SKIP\t{path}\texpected <system>/results/<size>/<date>/<machine>.json")
        continue
    size = parts[2]
    machine = parts[4]
    if machine.endswith(".json"):
        machine = machine[:-5]
    if size in SIZE_ORDER:
        if size not in allowed:
            allowed[size] = board_machines(root, size, load_size_config(size)["machine"])
        if machine not in allowed[size]:
            print(
                f"SKIP\t{path}\tmachine {machine!r} is not on the {size} board "
                f"({', '.join(allowed[size])})"
            )
            continue
    print(f"KEEP\t{path}\t")
PY
)

# Reads "<KEEP|SKIP|REJECT><TAB><path><TAB><reason>" lines and leaves the kept
# paths in the global `accepted`.
apply_verdicts() {
    local verdict decision path reason
    accepted=()
    for verdict in "$@"; do
        if [ -z "${verdict}" ]; then
            continue
        fi
        IFS=$'\t' read -r decision path reason <<< "${verdict}"
        if [ "${decision}" = "KEEP" ]; then
            accepted+=("${path}")
        else
            note "Skipped \`${path}\`: ${reason}"
            # Keep the checkout clean, so the skipped file cannot reach the commit.
            git checkout -- "${path}" 2>/dev/null || rm -f "${path}"
        fi
    done
}

apply_verdicts "${verdicts[@]}"

if [ "${#accepted[@]}" -eq 0 ]; then
    note "No result file is on a board for its size; nothing to publish."
    exit 0
fi

# --- check the text -----------------------------------------------------------

# The files are shown on the website, and the "Validate results" workflow does
# not run on the pull request of this script (it is opened with GITHUB_TOKEN),
# so the text of every file is checked here, by the rule of validate-results.py.
# The assignment carries the exit status, so -e aborts on a checker failure.
text_out="$(python3 tools/check-result-text.py "${accepted[@]}")"
mapfile -t verdicts <<< "${text_out}"
apply_verdicts "${verdicts[@]}"

if [ "${#accepted[@]}" -eq 0 ]; then
    note "No result file passed the text check; nothing to publish."
    exit 0
fi

# --- filter by binary provenance ----------------------------------------------

# Any run that does not set report=1 POSTs under a board path, so a debug or
# pull-request run can land a ClickHouse result measured with a binary that is
# not on master. Such a result is not comparable to the rest of the board and
# it stops tools/plan-comp-promql-benchmarks.py, which needs the commit range
# between the board hash and the current master binary.
#
# The check fails closed, so a GitHub outage rejects rather than publishes. A
# sink row lives for 24 hours and the collector runs hourly, so a rejection on
# a transient failure retries on its own.
#
# The assignment carries the exit status, so -e aborts on a checker failure
# rather than publishing results nothing vouched for.
provenance_out="$(python3 tools/check-board-provenance.py --root . "${accepted[@]}")"
mapfile -t verdicts <<< "${provenance_out}"
apply_verdicts "${verdicts[@]}"

if [ "${#accepted[@]}" -eq 0 ]; then
    note "No result file passed the binary provenance check; nothing to publish."
    exit 0
fi

# --- raise the adapter pins ---------------------------------------------------

# A scheduled run can measure a release newer than the pin in benchmark.sh,
# because the scheduler dispatches max(pin, latest release).
# The assignment carries the exit status, so -e aborts on a bumper failure
# rather than publishing results whose pin did not move.
bump_out="$(python3 tools/bump-adapter-pins.py --root . ${DRY_RUN:+--dry-run} "${accepted[@]}")"
mapfile -t bumped < <(printf '%s' "${bump_out}")
if [ "${#bumped[@]}" -gt 0 ]; then
    note "Raised adapter pins:"
    for f in "${bumped[@]}"; do note "- \`$f\`"; done
fi

# --- publish ------------------------------------------------------------------

git add -- "${accepted[@]}"
if [ -z "${DRY_RUN}" ] && [ "${#bumped[@]}" -gt 0 ]; then
    git add -- "${bumped[@]}"
fi
if git diff --cached --quiet; then
    note "JSON files unchanged; nothing to publish."
    exit 0
fi

if [ -n "${DRY_RUN}" ]; then
    note "DRY_RUN: would commit and publish the changes above."
    git diff --cached --stat
    exit 0
fi

# Same title and body as the other shell collectors (json/, hardware/).
runs=$(git diff --cached --name-only --relative -- '*/results/*.json' \
    | awk -F/ '{sub(/\.json$/, "", $5); print $1 "/" $3 "/" $5}' | sort -u | tr '\n' ' ' | xargs)
count=$(wc -w <<<"${runs}")
if [ "${count}" -le 4 ]; then
    title="timeseries: results for ${runs// /, }"
else
    title="timeseries: results for ${count} runs"
fi
body="Collected from the sink by \`timeseries/tools/collect-new-results.sh\`.

Runs: ${runs// /, }.

The result files are generated from \`sink.data\` (rows with \`kind: timeseries-benchmark\`,
sent by the machines launched by \`timeseries/run-benchmark.sh\`)."
if [ "${#bumped[@]}" -gt 0 ]; then
    body="${body}

Raise the adapter pins to the versions these results measured:
$(printf -- '- %s\n' "${bumped[@]}")"
fi

git -c user.name="${BOT_NAME}" -c user.email="${BOT_EMAIL}" \
    commit -q -m "${title}" -m "${body}"
git push -q -f origin "HEAD:refs/heads/${BRANCH}"

url=$(gh pr list --head "${BRANCH}" --state open --json url --jq '.[0].url')
if [ -z "${url}" ]; then
    url=$(gh pr create --head "${BRANCH}" --base main --title "${title}" --body "${body}")
    note "Opened ${url}"
else
    note "Updated ${url}"
fi
