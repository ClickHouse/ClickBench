# Makes JSON text safe to embed into a web page: inside a <script> element of
# an HTML file, or in a JavaScript file that may be inlined into one.
#
#   jq --compact-output . file.json | LC_ALL=C sed -f lib/json-for-html.sed
#
# The result files contain text that was not written by us (the comments of
# the hardware benchmark, the names of systems and machines, error messages),
# and the generate-results.sh scripts put them into the pages as they are.
# A string with "</script>" would end the script element, and what follows it
# would be parsed as HTML: the content of a result file would run as a script
# on the website.
#
# In JSON, the characters below can occur only inside strings, where \uXXXX is
# another way to write the same character, so the data does not change:
# "<" and ">" (</script>, <!--), "&", and the line separators U+2028 and
# U+2029 (line terminators in JavaScript before ES2019).
#
# Run it with LC_ALL=C, so that the last two expressions match the bytes of
# the UTF-8 encoding. Requires GNU sed (\xHH).
s/</\\u003c/g
s/>/\\u003e/g
s/&/\\u0026/g
s/\xe2\x80\xa8/\\u2028/g
s/\xe2\x80\xa9/\\u2029/g
