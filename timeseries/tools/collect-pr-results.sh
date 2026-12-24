#!/bin/bash -e

# Collect the results of the runs that benchmark-pr.yml launched for pull
# requests. Run hourly by .github/workflows/timeseries-collect-results.yml.
#
#   - An open pull request from this repository gets its results as commits, and
#     a comment about the runs that failed. A fork gets only the comment.
#   - The results that arrive after the merge go to the rolling pull request.
#
# Only the scripts of main run here, never the code of a pull request.
#
# The results must be pushed with GITHUB_TOKEN: such a push starts no workflow,
# while a push of the robot would ask to benchmark the pull request again.
# MAIN_CHECKOUT (with MAIN_GH_TOKEN) is a checkout with the robot's token, for
# the rolling pull request; by default this one is used.

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

export SINCE_HOURS="${SINCE_HOURS:-24}"
[[ "$SINCE_HOURS" =~ ^[0-9]+$ ]] || { echo "SINCE_HOURS must be a number of hours" >&2; exit 1; }
MAIN_CHECKOUT="${MAIN_CHECKOUT:-$(git rev-parse --show-toplevel)}"
CH() { clickhouse-client ${CONNECTION_PARAMS} "$@"; }

note() {
    echo "$@"
    if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then echo "$@" >> "${GITHUB_STEP_SUMMARY}"; fi
}

# Drop the result files that an earlier pass fetched into a checkout.
clean() {
    git -C "$1/timeseries" checkout -q -- '*/results/*'
    git -C "$1/timeseries" clean -fdq -- '*/results/*'
}

# Comment on the failed runs of a pull request that have no comment yet. Anyone
# can write to the sink, so only fields of a known shape are shown, and one
# comment lists at most 20 runs. The caller checks the status, which turns -e off
# in here.
report_failures() {
    local pr="$1" posted found rows="" run_id system size machine rc
    posted="$(gh api --paginate "repos/{owner}/{repo}/issues/${pr}/comments" --jq '.[].body')" || return 1
    found="$(CH --query "
        SELECT JSONExtractString(content, 'run_id') AS run_id, JSONExtractString(content, 'systems') AS system,
            JSONExtractString(content, 'size') AS size, JSONExtractString(content, 'machine') AS machine,
            JSONExtractString(content, 'exit_status') AS rc
        FROM sink.data
        WHERE time >= now() - INTERVAL ${SINCE_HOURS} HOUR
          AND JSONExtractString(content, 'kind') = 'timeseries-benchmark-failure'
          AND JSONExtractString(content, 'clickbench_pr') = '${pr}'
          AND match(run_id, '^[0-9a-f-]{36}\$') AND match(system, '^[a-z0-9-]{1,50}\$')
          AND size IN ('S', 'M', 'L', 'XL', 'XXL') AND match(machine, '^[a-z0-9.-]{1,30}\$') AND match(rc, '^[0-9]{1,3}\$')
        ORDER BY time
        LIMIT 1 BY run_id
        LIMIT 20
        FORMAT TSV")" || return 1
    while IFS=$'\t' read -r run_id system size machine rc; do
        if [ -z "${run_id}" ] || grep -qF "${run_id}" <<< "${posted}"; then continue; fi
        rows+="- \`${system}\` ${size} on ${machine}: exit status ${rc}, [log](https://benchmark.clickhouse.com/live.html#${run_id})"$'\n'
    done <<< "${found}"
    if [ -z "${rows}" ]; then return 0; fi
    if [ -n "${DRY_RUN:-}" ]; then
        note "DRY_RUN: would comment on #${pr}:"$'\n'"${rows}"
        return 0
    fi
    gh pr comment "${pr}" --body "Benchmark runs that failed:

${rows}"
}

prs="$(CH --query "
    SELECT DISTINCT JSONExtractString(content, 'clickbench_pr') AS pr
    FROM sink.data
    WHERE time >= now() - INTERVAL ${SINCE_HOURS} HOUR
      AND JSONExtractString(content, 'kind') IN ('timeseries-benchmark', 'timeseries-benchmark-failure')
      AND match(pr, '^[1-9][0-9]{0,8}\$')
    ORDER BY pr
    FORMAT TSV")"

failed=
for pr in ${prs}; do
    # The number comes from the sink, so it may not be a pull request at all.
    if ! info="$(gh pr view "${pr}" --json state,headRefName,isCrossRepository)"; then
        note "#${pr} is not a pull request; skipped."
        continue
    fi
    # The collectors merge some of their own pull requests without a review, so a
    # row of the sink must not add a file to them. No run is launched for them.
    if [[ "$(jq -r .headRefName <<< "${info}")" == auto-results/* ]]; then
        note "#${pr} is a pull request of the collectors; skipped."
        continue
    fi
    case "$(jq -r .state <<< "${info}")" in
        MERGED)
            clean "${MAIN_CHECKOUT}"
            PR="${pr}" GH_TOKEN="${MAIN_GH_TOKEN:-${GH_TOKEN:-}}" \
                "${MAIN_CHECKOUT}/timeseries/tools/collect-new-results.sh" || failed="${failed} #${pr}"
            ;;
        OPEN)
            report_failures "${pr}" || failed="${failed} #${pr}"
            if [ "$(jq -r .isCrossRepository <<< "${info}")" = "true" ]; then
                note "#${pr} is from a fork: its results are not committed."
                continue
            fi
            clean "$(git rev-parse --show-toplevel)"
            PR="${pr}" PR_HEAD_BRANCH="$(jq -r .headRefName <<< "${info}")" \
                tools/collect-new-results.sh || failed="${failed} #${pr}"
            ;;
    esac
done

if [ -n "${failed}" ]; then
    note "Could not collect the results of${failed}."
    exit 1
fi
