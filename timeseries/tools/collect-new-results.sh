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
#   5. publish the ClickHouse results that passed step 4 on the branch
#      auto-results/timeseries-clickhouse and merge that pull request,
#   6. publish every other result on the branch auto-results/timeseries, in one
#      rolling pull request that a maintainer merges.
#
# Only ClickHouse results merge on their own: nothing proves that a sink row
# comes from a real run, but their binary has passed the provenance check.
#
# The runs launched for a pull request are not taken, unless PR=<number> asks
# for them (see tools/collect-pr-results.sh). With PR_HEAD_BRANCH they are
# committed to that branch, and otherwise they all go to the rolling pull request.
#
# While a pull request is open, each run commits on top of its branch, so a
# result stays in it until it is merged or closed, however old its sink row.
# Without an open pull request the branch starts again from main.
#
#   CONNECTION_PARAMS='--user <user> --password *** --host play.clickhouse.com --secure' \
#       tools/collect-new-results.sh
#
# DRY_RUN=1 does everything except committing, pushing, opening, editing and
# merging, and prints what each branch would get.

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

SINCE_HOURS="${SINCE_HOURS:-24}"
BRANCH="${BRANCH:-auto-results/timeseries}"
TRUSTED_BRANCH="${TRUSTED_BRANCH:-auto-results/timeseries-clickhouse}"
DRY_RUN="${DRY_RUN:-}"
PR="${PR:-}"
PR_HEAD_BRANCH="${PR_HEAD_BRANCH:-}"
BOT_NAME="github-actions[bot]"
BOT_EMAIL="41898282+github-actions[bot]@users.noreply.github.com"

note() {
    echo "$@"
    if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then echo "$@" >> "${GITHUB_STEP_SUMMARY}"; fi
}

# The URL of the open pull request from <branch> in this repository, if any. A
# fork pull request may have a head branch of the same name; it does not count.
open_pr() {
    gh pr list --head "$1" --state open --json url,isCrossRepository \
        --jq '[.[] | select(.isCrossRepository | not)][0].url // empty'
}

merge_pr() {
    local attempt
    if [ -n "${DRY_RUN}" ]; then
        note "DRY_RUN: would merge $1"
        return 0
    fi
    # Retry: GitHub may still be computing mergeability right after the push.
    for attempt in 1 2 3; do
        if gh pr merge "$1" --merge --delete-branch; then
            note "Merged $1"
            return 0
        fi
        sleep 10
    done
    note "Could not merge $1; it is left open, and the next run tries again."
}

# Every run that ends early still retries the merge of an open ClickHouse pull
# request whose merge failed before.
finish() {
    local url
    if [ -n "${PR}" ]; then exit 0; fi
    url="$(open_pr "${TRUSTED_BRANCH}")"
    if [ -n "${url}" ]; then
        note "${url} is still open."
        merge_pr "${url}"
    fi
    exit 0
}

worktrees=()
cleanup() {
    local w
    for w in "${worktrees[@]}"; do
        git worktree remove --force "${w}" 2>/dev/null || rm -rf "${w}"
    done
}
trap cleanup EXIT

PREFIX="$(git rev-parse --show-prefix)"   # "timeseries/"

# --- fetch --------------------------------------------------------------------

# A pull request can add a system, so its own tree tells which ones exist.
SYSTEMS_ROOT="${ROOT}"
if [ -n "${PR_HEAD_BRANCH}" ]; then
    git fetch -q --depth=1 origin "refs/heads/${PR_HEAD_BRANCH}"
    pr_wt="$(mktemp -d)"
    worktrees+=("${pr_wt}")
    git worktree add -q --detach "${pr_wt}" FETCH_HEAD
    SYSTEMS_ROOT="${pr_wt}/${PREFIX}"
fi

SINCE_HOURS="${SINCE_HOURS}" PR="${PR}" SYSTEMS_ROOT="${SYSTEMS_ROOT}" tools/fetch-run-results.sh

mapfile -t changed < <(git ls-files --others --modified --exclude-standard -- '*/results/*.json' | sort -u)
if [ "${#changed[@]}" -eq 0 ]; then
    note "No new results in the last ${SINCE_HOURS} hours."
    finish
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
    finish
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
    finish
fi

# --- filter by binary provenance ----------------------------------------------

# Any run that does not set report=1 POSTs under a board path, so a debug or
# pull-request run can land a ClickHouse result measured with a binary that is
# not on master. Such a result is not comparable to the rest of the board and
# it stops tools/plan-comp-promql-benchmarks.py, which needs the commit range
# between the board hash and the current master binary.
#
# The check fails closed, so a GitHub outage rejects rather than publishes.
# The sink keeps its rows and the collector runs hourly, so a row rejected on
# a transient failure is checked again on every run while it is within
# SINCE_HOURS.
#
# The assignment carries the exit status, so -e aborts on a checker failure
# rather than publishing results nothing vouched for.
provenance_out="$(python3 tools/check-board-provenance.py --root . "${accepted[@]}")"
mapfile -t verdicts <<< "${provenance_out}"
apply_verdicts "${verdicts[@]}"

if [ "${#accepted[@]}" -eq 0 ]; then
    note "No result file passed the binary provenance check; nothing to publish."
    finish
fi

# --- split --------------------------------------------------------------------

# A ClickHouse result has passed the provenance check, so it can merge without a
# review, unless it was measured for a pull request. Every other result waits for
# a maintainer.
trusted=()
review=()
for f in "${accepted[@]}"; do
    case "${PR:+pr/}${f}" in
        clickhouse/results/*) trusted+=("${f}") ;;
        *) review+=("${f}") ;;
    esac
done

# --- publish ------------------------------------------------------------------

MAIN_SHA="$(git rev-parse HEAD)"

# The files of the pull request at <url> (empty for a new one) plus those of
# the commit at HEAD of the worktree <wt>, one repo-relative path per line.
# A diff against main would also list what main changed after the branch was
# made; the pull request's own list does not, and the commit just pushed is
# added in case GitHub has not caught up with it yet.
pr_files() {
    local wt="$1" url="$2"
    git -C "${wt}" diff-tree --no-commit-id --name-only --no-renames -r HEAD
    if [ -n "${url}" ]; then
        gh api --paginate "repos/{owner}/{repo}/pulls/${url##*/}/files" --jq '.[].filename'
    fi
}

# "<system>/<size>/<machine> ..." for the result files among the paths on stdin.
runs_of() {
    sed -n "s|^${PREFIX}\([^/]*/results/.*\.json\)\$|\1|p" \
        | awk -F/ '{sub(/\.json$/, "", $5); print $1 "/" $3 "/" $5}' | sort -u | tr '\n' ' ' | xargs
}

title_of() {
    local count
    count=$(wc -w <<<"$1")
    if [ "${count}" -le 4 ]; then
        echo "timeseries: results for ${1// /, }"
    else
        echo "timeseries: results for ${count} runs"
    fi
}

# publish <branch> <merge: 1 or empty> <file>...
#
# Commits the files on top of the branch's open pull request, or on main when
# none is open, pushes, opens or updates the pull request, and merges it when
# asked. Nothing new means no commit and no push.
publish() {
    local branch="$1" merge="$2"
    shift 2
    local files=("$@")
    local url base wt runs title body f

    url="$(open_pr "${branch}")"

    if [ "${#files[@]}" -eq 0 ]; then
        if [ -n "${url}" ] && [ -n "${merge}" ]; then
            note "Nothing new for ${branch}; ${url} is still open."
            merge_pr "${url}"
        fi
        return 0
    fi

    if [ -n "${url}" ]; then
        git fetch -q --depth=1 origin "refs/heads/${branch}"
        base="FETCH_HEAD"
        note "Building on ${url}."
    else
        # A merged or closed pull request leaves a stale branch: never build on it.
        base="${MAIN_SHA}"
    fi
    wt="$(mktemp -d)"
    worktrees+=("${wt}")
    git worktree add -q --detach "${wt}" "${base}"

    for f in "${files[@]}"; do
        mkdir -p "${wt}/${PREFIX}$(dirname "${f}")"
        cp -- "${f}" "${wt}/${PREFIX}${f}"
    done

    git -C "${wt}/${PREFIX}" add -- "${files[@]}"
    if git -C "${wt}" diff --cached --quiet; then
        note "Nothing new for ${branch}."
        if [ -n "${url}" ] && [ -n "${merge}" ]; then merge_pr "${url}"; fi
        return 0
    fi

    if [ -n "${DRY_RUN}" ]; then
        note "DRY_RUN: would commit to ${branch} on ${url:-main}${merge:+ and merge it}:"
        git -C "${wt}" diff --cached --stat
        return 0
    fi

    git -C "${wt}" -c user.name="${BOT_NAME}" -c user.email="${BOT_EMAIL}" \
        commit -q -m "$(title_of "$(printf "${PREFIX}%s\n" "${files[@]}" | runs_of)")"

    # The title and body name every result of the pull request, not only the
    # ones of this run. The assignment carries the exit status, so -e aborts
    # before pushing when the list of the pull request cannot be read.
    local all
    all="$(pr_files "${wt}" "${url}")"
    runs="$(runs_of <<<"${all}")"
    title="$(title_of "${runs}")"
    body="Collected from the sink by \`timeseries/tools/collect-new-results.sh\`.

Runs: ${runs// /, }.

The result files are generated from \`sink.data\` (rows with \`kind: timeseries-benchmark\`,
sent by the machines launched by \`timeseries/run-benchmark.sh\`)."
    if [ -n "${merge}" ]; then
        body="${body}

These are ClickHouse results whose binary passed \`tools/check-board-provenance.py\`, so this pull request is merged by the collector."
    else
        body="${body}

Nothing proves that a sink row comes from a real run, so a maintainer merges this pull request. Later runs add their results on top of it."
    fi

    if [ -n "${url}" ]; then
        # On top of the open branch: no force, so a maintainer's commit survives,
        # and a push that races one fails and is retried next hour.
        git -C "${wt}" push -q origin "HEAD:refs/heads/${branch}"
        # REST, not `gh pr edit`: that one also queries fields that need the
        # `read:org` scope, which the robot's token does not have.
        gh api -X PATCH "repos/{owner}/{repo}/pulls/${url##*/}" \
            -f title="${title}" -f body="${body}" >/dev/null
        note "Updated ${url}"
    else
        git -C "${wt}" push -q -f origin "HEAD:refs/heads/${branch}"
        url=$(gh pr create --head "${branch}" --base main --title "${title}" --body "${body}")
        note "Opened ${url}"
    fi

    if [ -n "${merge}" ]; then merge_pr "${url}"; fi
}

# Commit the files to the pull request that they were measured for. No force: a
# push that races another one fails and is retried next hour.
publish_pr() {
    local f
    for f in "$@"; do
        mkdir -p "${pr_wt}/${PREFIX}$(dirname "${f}")"
        cp -- "${f}" "${pr_wt}/${PREFIX}${f}"
    done
    git -C "${pr_wt}/${PREFIX}" add -- "$@"
    if git -C "${pr_wt}" diff --cached --quiet; then
        note "Nothing new for #${PR}."
        return 0
    fi
    if [ -n "${DRY_RUN}" ]; then
        note "DRY_RUN: would commit to #${PR}:"
        git -C "${pr_wt}" diff --cached --stat
        return 0
    fi
    git -C "${pr_wt}" -c user.name="${BOT_NAME}" -c user.email="${BOT_EMAIL}" \
        commit -q -m "$(title_of "$(git -C "${pr_wt}" diff --cached --name-only | runs_of)")"
    git -C "${pr_wt}" push -q origin "HEAD:refs/heads/${PR_HEAD_BRANCH}"
    note "Committed the results to #${PR}."
}

if [ -n "${PR_HEAD_BRANCH}" ]; then
    publish_pr "${accepted[@]}"
    exit 0
fi

publish "${TRUSTED_BRANCH}" 1 "${trusted[@]}"
publish "${BRANCH}" "" "${review[@]}"
