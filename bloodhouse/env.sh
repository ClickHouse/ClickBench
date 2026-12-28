#!/bin/bash
port=18123

running() {
    [ -f server.pid ] && read -r pid < server.pid &&
        [[ $pid =~ ^[0-9]+$ && /proc/$pid/exe -ef .clickbench/bloodhouse-server ]]
}

sql() {
    # Buffer the result so a late query error still sets the HTTP status.
    curl -sS --fail-with-body "http://127.0.0.1:$port/?wait_end_of_query=1" "$@"
}
