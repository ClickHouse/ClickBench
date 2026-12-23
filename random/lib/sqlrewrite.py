"""Rewrites of the generated queries for ClickHouse, so that it answers them
with the standard SQL semantics, as the settings in reference-settings do for
the rest.

ClickHouse's LENGTH, SUBSTRING, LOWER and UPPER work on bytes (and on ASCII
letters only): the standard functions, as in PostgreSQL and DuckDB, work on
characters. The generated data has non-ASCII text, so the results differ.
The rewrite replaces them with the UTF-8 variants, which count characters.
CHAR_LENGTH is already the character length in ClickHouse. The generator
rejects the forms that have no UTF-8 variant with the same syntax
(SUBSTRING ... FROM ... FOR, POSITION ... IN).
"""

import re

FUNCTIONS = {"LENGTH": "lengthUTF8", "SUBSTRING": "substringUTF8", "SUBSTR": "substringUTF8",
             "LOWER": "lowerUTF8", "UPPER": "upperUTF8"}
CALL = re.compile(r"\b(" + "|".join(FUNCTIONS) + r")\s*\(", re.I)


def clickhouse_standard(sql):
    """Replaces the byte-wise string functions with the UTF-8 ones, outside of
    string literals."""
    parts = re.split(r"('(?:[^'\\]|\\.|'')*')", sql)
    return "".join(p if i % 2 else CALL.sub(lambda m: FUNCTIONS[m.group(1).upper()] + "(", p)
                   for i, p in enumerate(parts))


# A string, a quoted name, a word, or any other character.
TOKEN = re.compile(r"""'(?:[^'\\]|\\.|'')*'|"(?:[^"]|"")*"|`[^`]*`|\w+|\s+|.""", re.S)
# The words that end the list of tables of a FROM clause.
AFTER_FROM = {"WHERE", "PREWHERE", "GROUP", "HAVING", "ORDER", "LIMIT", "OFFSET", "FETCH", "QUALIFY", "WINDOW",
              "UNION", "INTERSECT", "EXCEPT", "SETTINGS", "FORMAT", "SELECT"}
# The words that can follow a table in the list and are not its alias.
NOT_AN_ALIAS = AFTER_FROM | {"JOIN", "INNER", "LEFT", "RIGHT", "FULL", "CROSS", "OUTER", "ON", "USING", "NATURAL",
                             "SEMI", "ANTI", "ANY", "ALL", "ASOF", "GLOBAL", "ARRAY", "FINAL", "SAMPLE"}


def rename_table(sql, name, table="hits"):
    """The query with the table `table` read under another name, for a
    system that keeps it elsewhere (lake.`clickbench.hits`). Only where it is
    a table: after FROM, JOIN or a comma in the list of tables - not a column,
    its qualifier or an alias of the same name (COUNT(*) AS hits), nor a
    string. A table without an alias keeps the old name as its alias, so that
    the columns qualified with it (hits.URL) still resolve."""
    tokens = TOKEN.findall(sql)
    out = []
    # For every level of parentheses: whether the list of tables is being read.
    in_from = [False]
    previous = ""
    for i, token in enumerate(tokens):
        word = token.upper()
        if token.isspace():
            out.append(token)
            continue
        if token == "(":
            in_from.append(False)
        elif token == ")":
            if len(in_from) > 1:
                in_from.pop()
        elif word == "FROM":
            in_from[-1] = True
        elif word in AFTER_FROM:
            in_from[-1] = False
        following = next((t for t in tokens[i + 1:] if not t.isspace()), "")
        # Not the qualifier of a column: EXTRACT(HOUR FROM hits.EventTime).
        if token.lower() == table and in_from[-1] and previous in ("FROM", "JOIN", ",") and following != ".":
            aliased = following.upper() == "AS" or (re.fullmatch(r"[A-Za-z_]\w*", following)
                                                   and following.upper() not in NOT_AN_ALIAS)
            token = name if aliased else f"{name} AS {table}"
        out.append(token)
        previous = word
    return "".join(out)


# The forms of the generated queries that have no equivalent in ClickHouse
# with the standard semantics.
UNSUPPORTED = [
    (re.compile(r"\bSUBSTR(ING)?\s*\([^()]*\bFROM\b", re.I), "SUBSTRING ... FROM (use SUBSTRING(s, start, length))"),
    (re.compile(r"\bPOSITION\s*\(", re.I), "POSITION (byte offsets in ClickHouse)"),
    (re.compile(r"\b(OCTET_LENGTH|BIT_LENGTH|LEFT|RIGHT|REVERSE)\s*\(", re.I), "a byte-wise string function"),
]


def unsupported(sql):
    for pattern, reason in UNSUPPORTED:
        if pattern.search(sql):
            return reason
    return None
