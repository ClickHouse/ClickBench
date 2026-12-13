#!/bin/bash -e

# Prints, as JSON, the groups of the randomized benchmark to write a
# whitepaper of. Run by .github/workflows/random-benchmark-whitepaper.yml.
#
#   random/whitepaper/find-groups.sh          # the finished groups without one
#   GROUP=<id> random/whitepaper/find-groups.sh   # this group, whatever its state
#
# A whitepaper is written once for a state of the results of a group. What
# records it is an artifact of the workflow, the marker: its name has the id
# of the group and the fingerprint of its results (build.py --pending), so
# a group whose results changed afterwards gets a new whitepaper. A build
# that failed leaves the marker "<name>-failed"; after MAX_ATTEMPTS of them
# the group is left alone until somebody names it (GROUP).
#
# Needs gh with a token that can read the artifacts (actions: read) and
# GITHUB_REPOSITORY.

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MAX_ATTEMPTS="${MAX_ATTEMPTS:-3}"
DAYS="${DAYS:-7}"

if [ -n "${GROUP:-}" ]; then
    exec python3 "${HERE}/build.py" --pending --group "${GROUP}"
fi

artifacts() {
    gh api "repos/${GITHUB_REPOSITORY}/actions/artifacts?name=$1&per_page=1" --jq '.total_count'
}

built=$(mktemp)
trap 'rm -f "${built}"' EXIT
for marker in $(python3 "${HERE}/build.py" --pending --days "${DAYS}" | jq -r '.[].marker'); do
    if [ "$(artifacts "${marker}")" -gt 0 ] || [ "$(artifacts "${marker}-failed")" -ge "${MAX_ATTEMPTS}" ]; then
        echo "${marker}" >> "${built}"
    fi
done
python3 "${HERE}/build.py" --pending --days "${DAYS}" --built "${built}"
