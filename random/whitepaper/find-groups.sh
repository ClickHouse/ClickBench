#!/bin/bash

# Prints, as JSON, the groups of the randomized benchmark to write a
# whitepaper of. Run by .github/workflows/random-benchmark-whitepaper.yml.
#
#   random/whitepaper/find-groups.sh              # the finished groups without one
#   GROUP=<id> random/whitepaper/find-groups.sh   # this group, whatever its state
#
# A whitepaper is written by itself only about a group that this repository
# launched. The results come from a sink that accepts rows from anyone, so a
# group file alone is no proof of a launch: the launcher workflow
# (random-benchmark.yml) leaves the artifact "random-group-<id>", and a group
# without it gets a whitepaper only when somebody names it (GROUP).
#
# A whitepaper is written once for a state of the results of a group. What
# records it is an artifact of the whitepaper workflow, the marker: its name
# has the id of the group and the fingerprint of its results (build.py
# --pending), so a group whose results changed afterwards gets a new
# whitepaper. A build that failed leaves the marker "<name>-failed"; after
# MAX_ATTEMPTS of them the group is left alone until somebody names it.
#
# Needs gh with a token that can read the artifacts (actions: read) and
# GITHUB_REPOSITORY. If the artifacts cannot be read, the script fails: no
# answer is not the answer that nothing is written yet.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MAX_ATTEMPTS="${MAX_ATTEMPTS:-3}"
DAYS="${DAYS:-7}"

if [ -n "${GROUP:-}" ]; then
    exec python3 "${HERE}/build.py" --pending --group "${GROUP}"
fi

# The number of the artifacts with this name that a workflow of this
# repository made. The runs of pull requests from forks upload artifacts into
# the repository too; those do not count.
artifacts() {
    local count
    count=$(gh api "repos/${GITHUB_REPOSITORY}/actions/artifacts?name=$1&per_page=100" \
        --jq '[.artifacts[] | select(.workflow_run.head_repository_id == .workflow_run.repository_id)] | length') || count=""
    if ! [[ "${count}" =~ ^[0-9]+$ ]]; then
        echo "find-groups: cannot read the artifacts named $1" >&2
        return 1
    fi
    echo "${count}"
}

candidates=$(python3 "${HERE}/build.py" --pending --days "${DAYS}")
skip=$(mktemp)
trap 'rm -f "${skip}"' EXIT
while read -r group marker; do
    launched=$(artifacts "random-group-${group}")
    if [ "${launched}" -eq 0 ]; then
        echo "find-groups: ${group} has no record of a launch by this repository: no whitepaper unless it is named" >&2
        echo "${marker}" >> "${skip}"
        continue
    fi
    written=$(artifacts "${marker}")
    failed=$(artifacts "${marker}-failed")
    if [ "${written}" -gt 0 ] || [ "${failed}" -ge "${MAX_ATTEMPTS}" ]; then
        echo "${marker}" >> "${skip}"
    fi
done < <(jq -r '.[] | "\(.group) \(.marker)"' <<<"${candidates}")
python3 "${HERE}/build.py" --pending --days "${DAYS}" --built "${skip}"
