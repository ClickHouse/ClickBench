#!/bin/bash

# Writes one JSON per (system, machine) under <system>/results/<YYYYMMDD>/<machine>.json,
# where YYYYMMDD is taken from the recorded UTC time of the result.
#
# `LIMIT 1 BY system, machine` without an explicit `ORDER BY` returned an
# arbitrary row per (system, machine) — for systems with several runs in
# the past week, that picked an older row's date for the output directory
# while the inner `ORDER BY time DESC LIMIT 1` still wrote the latest
# content. The result was JSON files landing in the wrong dated subdir
# and `generate-results.sh` never seeing today's entries. Order
# explicitly so LIMIT 1 BY keeps the latest row for each pair.
# clickbench_pr = 0 keeps runs launched for pull requests out of the
# published results - they are for the PR's review, not for the website.
#
# The names of the system and of the machine come from logs that anyone can
# insert into the sink, and they are pasted below into a query and into the
# path of a file that the query writes on this computer. So only the names
# made of letters, digits, "-", "_" and "." are taken (as collect-new-results.py
# does): a name with a quote would continue the query, and a name with a slash
# would lead out of the results directory. Review what the script wrote before
# committing it: validate-results.py checks the content of the files.
clickhouse-client $CONNECTION_PARAMS --query "
SELECT format(\$\$
    SELECT output FROM sink.results WHERE system = '{0}' AND machine = '{1}' AND clickbench_pr = 0 ORDER BY time DESC LIMIT 1
    INTO OUTFILE '{0}/results/{2}/{1}.json' TRUNCATE FORMAT Raw SETTINGS into_outfile_create_parent_directories = 1;
\$\$, system, machine, formatDateTime(time, '%Y%m%d', 'UTC')) FROM sink.results
WHERE time >= today() - INTERVAL 2 DAY AND clickbench_pr = 0
    AND match(system, '^[A-Za-z0-9][A-Za-z0-9_-]{0,63}\$') AND match(machine, '^[a-z0-9][a-z0-9._-]{0,63}\$')
ORDER BY time DESC LIMIT 1 BY system, machine FORMAT Raw
" | clickhouse-client $CONNECTION_PARAMS
