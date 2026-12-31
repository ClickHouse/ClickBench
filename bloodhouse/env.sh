#!/bin/bash
port=18123

running() {
    [ -f server.pid ] && read -r pid < server.pid &&
        [[ $pid =~ ^[0-9]+$ && /proc/$pid/exe -ef .clickbench/bloodhouse-server ]]
}

sql() {
    # Buffer the result so a late query error still sets the HTTP status.
    # Capture stdout in memory so non-2xx error bodies go to stderr (never
    # discarded by benchmark-common.sh's >/dev/null) while HTTP 200 stdout
    # and curl's stderr/timing (--write-out '%{stderr}...') stay untouched.
    local body rc=0
    body=$(
        local status=0
        curl -sS --fail-with-body "http://127.0.0.1:$port/?wait_end_of_query=1" "$@" || status=$?
        printf '\001%d' "$status"
    )
    rc=${body##*$'\001'}
    body=${body%$'\001'*}
    if [ "$rc" -ne 0 ]; then
        if [ -n "$body" ]; then
            [[ $body == *$'\n' ]] && printf '%s' "$body" >&2 || printf '%s\n' "$body" >&2
        fi
        return "$rc"
    fi
    printf '%s' "$body"
}
