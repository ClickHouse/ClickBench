#!/bin/bash -e

# This script will substitute the benchmark results into the HTML page.
# Note: editing HTML with sed may look strange, but at least we avoid using node.js and npm, and that's good.

# This is needed on Mac OS. Do `brew install coreutils`.
[ -n "$HOMEBREW_PREFIX" ] && PATH="${HOMEBREW_PREFIX}/opt/coreutils/libexec/gnubin:${PATH}"
if command -v gsed >/dev/null 2>&1
then
    alias sed='gsed'
fi

(
    sed '/^const data = \[$/q' index.html

    # The data goes inside a <script> element of the page, and the result files
    # contain text that was not written by us: see ../lib/json-for-html.sed.
    # The file name is passed as an argument, not pasted into the jq program.
    FIRST=1
    ls -1 results/*.json | while read -r file
    do
        [ "${FIRST}" = "0" ] && echo -n ','
        jq --compact-output --arg src "${file}" '. += {"source": $src}' "${file}"
        FIRST=0
    done | LC_ALL=C sed -f ../lib/json-for-html.sed

    echo ']; // end of data'
    sed '0,/^\]; \/\/ end of data$/d' index.html

) > index.html.new

mv index.html index.html.bak
mv index.html.new index.html
