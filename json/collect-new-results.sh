#!/bin/bash -e

# Collect new JSONBench results from the sink database and publish them.
# Run hourly by .github/workflows/json-collect-results.yml.
#
# A machine launched by run-benchmark.sh POSTs its result as one JSON document
# to sink.data (kind = "json-benchmark", see cloud-init.sh.in), together with
# the directory of the system, the dataset size, and the pull request number
# if the run was launched for a pull request. This script:
#
#   1. takes the latest complete result of every (system, dataset size,
#      machine) that arrived in the last SINCE_HOURS hours and writes it to
#      <system>/results/YYYYMMDD/<machine>_bluesky_<size>m.json, where
#      YYYYMMDD is the date of the run (older runs are kept, as in the main
#      ClickBench),
#   2. (data.generated.js is not touched: the website build, generate-results.yml,
#      regenerates it on main, so that pull requests don't conflict on it),
#   3. publishes the changes.
#
# Runs of the main branch (no PR number) are committed to the branch
# auto-results/json, and a pull request with them is opened and merged.
#
# With PR=<number>, only the runs launched for that pull request are taken
# (from any time, unless SINCE_HOURS is given), and with PUSH_PR=1 they are
# committed to the head branch of the pull request and a comment is posted.
# With PUBLISH_TO_MAIN=1 instead, they are published to main as the runs of
# main are: for the runs that finish after their pull request was merged.
# Otherwise the files are left in the working tree (e.g. for a local run).
#
#   CONNECTION_PARAMS='--user sink --host play.clickhouse.com --secure' ./collect-new-results.sh
#   PR=123 ./collect-new-results.sh
#
# DRY_RUN=1 does everything except pushing, opening, merging and commenting.

# JSON_DIR: the json/ directory of the checkout to collect into, if not this
# one: the workflow runs the script of main on a checkout of a pull request.
# SCRIPTS is the directory of this script, which the checks are run from. The
# Python below runs with -I, so that it imports nothing from the current
# directory: that can be the checkout of a pull request.
SCRIPTS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HERE="${JSON_DIR:-${SCRIPTS}}"
cd "${HERE}"

: "${CONNECTION_PARAMS:=--user sink --host play.clickhouse.com --secure}"
CH() { clickhouse-client ${CONNECTION_PARAMS} "$@"; }

PR="${PR:-}"
PUSH_PR="${PUSH_PR:-}"
# With PR=<number>, publish the results to main (as the runs of main are),
# for a pull request that is already merged.
PUBLISH_TO_MAIN="${PUBLISH_TO_MAIN:-}"
if [ -n "${PR}" ]; then
    SINCE_HOURS="${SINCE_HOURS:-87600}"
else
    SINCE_HOURS="${SINCE_HOURS:-24}"
fi
[[ "${SINCE_HOURS}" =~ ^[0-9]+$ ]] || { echo "SINCE_HOURS must be a number of hours" >&2; exit 1; }
[[ "${PR}" =~ ^[0-9]*$ ]] || { echo "PR must be a number" >&2; exit 1; }
BRANCH="${BRANCH:-auto-results/json}"
DRY_RUN="${DRY_RUN:-}"
BOT_NAME="github-actions[bot]"
BOT_EMAIL="41898282+github-actions[bot]@users.noreply.github.com"
TMP="$(mktemp -d)"
trap 'rm -rf "${TMP}"' EXIT

note() {
    echo "$@"
    if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then echo "$@" >> "${GITHUB_STEP_SUMMARY}"; fi
}

# The sink accepts inserts from anyone on the Internet, so a row of it is only a
# claim that a benchmark ran. Every row of the kind is checked by
# check-results.py, which selects the runs (of the pull request, or of main),
# takes the latest valid result of every (system, size, machine) and builds the
# result files from the checked values: a complete result has a time for every
# query, and at least one of them is not null. The results that are published
# to main must also describe the system the way its template.json does.
#
# JSONEachRow, so that a row is one line whatever its content has inside; the
# latest row first.
CH --query "
    SELECT content
    FROM sink.data
    WHERE time >= now() - INTERVAL ${SINCE_HOURS} HOUR
      AND JSONExtractString(content, 'kind') = 'json-benchmark'
      AND length(content) < 100000
    ORDER BY time DESC
    LIMIT 10000
    FORMAT JSONEachRow" > "${TMP}/rows.jsonl"

if [ -n "${PR}" ] && [ -z "${PUBLISH_TO_MAIN}" ]; then target=pr; else target=main; fi
complete=$(python3 -I "${SCRIPTS}/check-results.py" results "${TMP}/rows.jsonl" "${PR}" "${target}")

# --- failed runs ---------------------------------------------------------------------

# The latest run of every (system, size, machine), by its log, if it failed: it exited
# with an error, or no query succeeded (e.g. every query was rejected). A failed run
# sends only its log, so the system, size and machine come from the log, and the error
# is its last line that looks like one. The page shows such systems as failed at that
# size (if they worked at a smaller one), so a failure is recorded as a result file
# with an "error" field, which a later successful run replaces.
if [ -n "${PR}" ]; then
    LOGS="m[3] = '${PR}'"
else
    LOGS="m[3] = '' AND position(content, '\nRepository: ClickHouse/ClickBench, branch: main\n') > 0"
fi
CH --query "
    SELECT dir, size, machine, toDate(t) AS day, err
    FROM
    (
        SELECT m[1] AS dir, toUInt32(m[2]) AS size,
            extract(content, '\nExit status: [0-9]+, instance type: ([a-z0-9.-]+),') AS machine,
            argMax(toUInt32OrZero(extract(content, '\nExit status: ([0-9]+)')), time) AS exit,
            argMax(match(content, '\n\\\\[[0-9][^\n]*\\\\],\n'), time) AS any_query_succeeded,
            -- The last line that starts like an error message, or else the last one
            -- that mentions an error.
            argMax(left(if(notEmpty(errors), errors[-1], if(notEmpty(mentions), mentions[-1], '')), 300), time) AS err,
            max(time) AS t
        FROM
        (
            SELECT extractGroups(content, '^JSONBench system: ([a-z0-9_-]+), size: ([0-9]+)m, PR: ([0-9]*)\n') AS m, content, time,
                arrayFilter(l -> NOT startsWith(l, 'Exit status') AND NOT startsWith(l, 'load: skipped'),
                    arrayMap(l -> trim(replaceRegexpAll(l, '\x1B\\\\[[0-9;]*m', '')), splitByChar('\n', content))) AS lines,
                arrayFilter(l -> match(l, '^(ERROR|FATAL|PANIC|Error|error|Failed|✘)'), lines) AS errors,
                arrayFilter(l -> match(l, '(?i)(error|fail|exceed|timeout|traceback|not supported|refus|denied|killed|panic)'), lines) AS mentions
            FROM sink.data
            WHERE time >= now() - INTERVAL ${SINCE_HOURS} HOUR
              AND startsWith(content, 'JSONBench system: ')
              AND position(content, '\nExit status: ') > 0
        )
        WHERE length(m) = 3 AND ${LOGS} AND machine != ''
        GROUP BY dir, size, machine
    )
    WHERE size IN (1, 10, 100, 1000) AND (exit != 0 OR NOT any_query_succeeded)
    FORMAT TSVRaw" > "${TMP}/failed.tsv"

python3 -I "${SCRIPTS}/check-results.py" failed "${TMP}/failed.tsv"

# --- what arrived --------------------------------------------------------------------

# Every run sends its log, starting with 'JSONBench system: <dir>, size: <n>m, PR: <pr>',
# whether or not it produced a result.
started=$(CH --query "
    SELECT DISTINCT concat(m[1], '/', m[2], 'm') AS run
    FROM (SELECT extractGroups(content, '^JSONBench system: ([a-z0-9_-]+), size: ([0-9]+)m, PR: ([0-9]*)\n') AS m
          FROM sink.data
          WHERE time >= now() - INTERVAL ${SINCE_HOURS} HOUR AND startsWith(content, 'JSONBench system: '))
    WHERE length(m) = 3 AND m[3] = '${PR}'
    ORDER BY run
    FORMAT TSV")
for run in ${started}; do
    if ! grep -qxF "${run}" <<<"${complete}"; then
        note "The run of \`${run}\` has not produced a complete result (still running, or failed)."
    fi
done

# A result whose content did not change is left as it was (a re-serialisation
# could still differ in the formatting).
prefix=$(git rev-parse --show-prefix)
while read -r f; do
    [ -z "${f}" ] && continue
    if git show "HEAD:${prefix}${f}" 2>/dev/null | python3 -I -c '
import json, sys
old = json.load(sys.stdin)
with open(sys.argv[1]) as fh:
    new = json.load(fh)
sys.exit(0 if old == new else 1)' "${f}"; then
        git checkout -q -- "${f}"
    fi
done < <(git diff --name-only --relative -- '*/results/*/*.json')

changed=$(git status --porcelain --untracked-files=all -- '*/results/*/*.json' | awk '{print $NF}' | sed "s|^${prefix}||" | sort | tr '\n' ' ' | xargs || true)
if [ -z "${changed}" ]; then
    note "No new JSONBench results${PR:+ of PR #${PR}} in the last ${SINCE_HOURS} hours."
    exit 0
fi
note "New or updated results: ${changed// /, }."


# --- publish -------------------------------------------------------------------------

runs=$(for f in ${changed}; do echo "${f%%/*}/$(basename "${f}" .json | sed 's/.*_bluesky_//')"; done | sort -u | tr '\n' ' ' | xargs)
count=$(wc -w <<<"${runs}")
if [ "${count}" -le 4 ]; then
    title="json: results for ${runs// /, }"
else
    title="json: results for ${count} runs"
fi
body="Collected from the sink by \`json/collect-new-results.sh\`.

Runs: ${runs// /, }.

The result files are generated from \`sink.data\` (rows with \`kind: json-benchmark\`,
sent by the machines launched by \`json/run-benchmark.sh\`)."

if [ -n "${DRY_RUN}" ]; then
    note "DRY_RUN: would publish \"${title}\""
    git status --short -- .
    exit 0
fi

if [ -n "${PR}" ] && [ -z "${PUBLISH_TO_MAIN}" ]; then
    [ -n "${PUSH_PR}" ] || exit 0
    git add -- '*/results/*/*.json'
    git -c "user.name=${BOT_NAME}" -c "user.email=${BOT_EMAIL}" commit -q -m "${title}" -m "${body}"
    git push -q origin "HEAD:refs/heads/${PR_HEAD_BRANCH:?PR_HEAD_BRANCH is required with PUSH_PR}"
    gh pr comment "${PR}" --body "${body}"
    note "Committed to PR #${PR}"
    exit 0
fi

git add -- '*/results/*/*.json'
git -c "user.name=${BOT_NAME}" -c "user.email=${BOT_EMAIL}" commit -q -m "${title}" -m "${body}"
git push -q --force origin "HEAD:refs/heads/${BRANCH}"

url=$(gh pr list --head "${BRANCH}" --state open --json url --jq '.[0].url')
if [ -z "${url}" ]; then
    url=$(gh pr create --head "${BRANCH}" --base main --title "${title}" --body "${body}")
    note "Opened ${url}"
else
    note "Updated ${url}"
fi

for attempt in 1 2 3; do
    if gh pr merge "${url}" --merge --delete-branch; then
        note "Merged ${url}"
        gh workflow run generate-results.yml --ref main || note "Could not start the website build."
        exit 0
    fi
    sleep 10
done
note "Could not merge ${url}; it is left open."
