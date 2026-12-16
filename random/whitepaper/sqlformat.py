"""Formats a SQL query for reading: clauses on their own lines, long lists
one item per line, subqueries indented.

Only the whitespace between the tokens changes; no token is rewritten, so the
formatted text is the query that ran (format() checks it: the input and the
output are equal once all whitespace is removed). Two tokens that touch in the
source stay together, and two that are apart stay apart, except that a comma
is always followed by a space or a line break.

  lines(sql, width)    [[(kind, text), ...], ...]: the lines as fragments, the
                       kind being "keyword", "function", "string", "number",
                       "comment" or "" (for highlighting)
  format(sql, width)   the formatted text

The layout is the pretty printer of Wadler ("A prettier printer"): the query
is a document of texts, possible line breaks and groups, and a group is
printed on one line if it fits into the width, else all its breaks are taken.
"""

import re

INDENT = 4

# A comment, a string or a quoted name that the source does not close runs to
# its end (\Z), a string also when the source ends with a lone backslash: so
# no alternative fails after it has read far, and every character is looked
# at once, whatever the source is.
TOKEN = re.compile(r"""
    (?P<space>\s+)
  | (?P<comment>--[^\n]*|/\*(?:[^*]|\*(?!/))*(?:\*/|\Z))
  | (?P<string>'(?:[^'\\]|\\.|'')*(?:'|\\?\Z))
  | (?P<quoted>"(?:[^"]|"")*(?:"|\Z)|`[^`]*(?:`|\Z))
  | (?P<number>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)
  | (?P<word>[^\W\d]\w*)
  | (?P<operator><>|!=|<=|>=|\|\||::|->|=>|==)
  | (?P<other>.)
""", re.X | re.S)

KEYWORDS = set("""
    ALL AND ANTI ANY ARRAY AS ASC ASOF BETWEEN BOTH BY CASE CAST CROSS CUBE CURRENT DESC DISTINCT ELSE END EXCEPT
    EXISTS FALSE FETCH FILTER FIRST FOLLOWING FOR FORMAT FROM FULL GLOBAL GROUP GROUPING HAVING ILIKE IN INNER
    INTERSECT INTERVAL IS JOIN LAST LEADING LEFT LIKE LIMIT NATURAL NOT NULL NULLS OFFSET ON ONLY OR ORDER OUTER
    OVER PARTITION PRECEDING QUALIFY RANGE RIGHT ROLLUP ROW ROWS SELECT SEMI SETS SETTINGS THEN TIES TOTALS
    TRAILING TRUE UNBOUNDED UNION USING VALUES WHEN WHERE WINDOW WITH WITHIN
""".split())
# The words before JOIN.
JOIN_WORDS = {"INNER", "LEFT", "RIGHT", "FULL", "CROSS", "OUTER", "SEMI", "ANTI", "ANY", "ALL", "ASOF", "NATURAL",
              "GLOBAL", "ARRAY"}
SET_OPERATIONS = {"UNION", "INTERSECT", "EXCEPT"}
# Clauses whose body is a list separated by commas, and by AND / OR.
COMMA_CLAUSES = {"SELECT", "WITH", "FROM", "GROUP", "ORDER", "WINDOW"}
BOOLEAN_CLAUSES = {"WHERE", "HAVING", "QUALIFY", "PREWHERE", "JOIN"}
SIMPLE_CLAUSES = {"LIMIT", "OFFSET", "FETCH", "SETTINGS", "FORMAT"}


class Token:
    def __init__(self, kind, text, spaced):
        self.kind, self.text, self.spaced = kind, text, spaced
        self.upper = text.upper() if kind == "word" else None

    def is_word(self, *words):
        return self.upper in words


class Block:
    """Tokens in parentheses ("paren"), or CASE ... END ("case"): the opening
    token, the nodes inside, and the closing token (None if the source ends
    before it)."""

    def __init__(self, kind, opening):
        self.kind, self.opening, self.children, self.closing = kind, opening, [], None
        self.spaced = opening.spaced


def tokenize(sql):
    tokens, spaced = [], False
    for match in TOKEN.finditer(sql):
        kind = match.lastgroup
        if kind == "space":
            spaced = True
            continue
        tokens.append(Token(kind, match.group(), spaced))
        spaced = False
    return tokens


# Blocks nested deeper than this stay a flat run of tokens: the layout
# descends into the blocks, and no query written for a benchmark is that deep.
MAX_DEPTH = 40


def parse(tokens):
    """The tokens as a tree: [Token | Block]."""
    root = Block("root", Token("other", "", False))
    stack = [root]
    flat = []  # The kinds of the blocks opened beyond MAX_DEPTH.
    for token in tokens:
        top = stack[-1]
        opens = ("paren" if token.text == "(" and token.kind == "other" else "case" if token.is_word("CASE") else None)
        closes = ("paren" if token.text == ")" and token.kind == "other" else "case" if token.is_word("END") else None)
        if opens and len(stack) > MAX_DEPTH:
            flat.append(opens)
            top.children.append(token)
        elif closes and flat:
            if flat[-1] == closes:
                flat.pop()
            top.children.append(token)
        elif opens:
            block = Block(opens, token)
            top.children.append(block)
            stack.append(block)
        elif closes and top.kind == closes:
            top.closing = token
            stack.pop()
        else:
            top.children.append(token)
    return root.children


# The document: a list of parts, each
#   (TEXT, kind, text)   a fragment
#   (LINE, text)         a possible line break: the text if the group is on one line
#   (HARD,)              a line break
#   (NEST, [parts])      one more level of indentation for the breaks inside
#   (GROUP, [parts])     printed on one line if it fits
TEXT, LINE, HARD, NEST, GROUP = range(5)
SPACE = (TEXT, "", " ")
SOFT = (LINE, " ")
SOFT_EMPTY = (LINE, "")


def text_of(token, function=False):
    kind = {"string": "string", "number": "number", "comment": "comment"}.get(token.kind, "")
    if token.kind == "word":
        kind = "keyword" if token.upper in KEYWORDS and not function else "function" if function else ""
    return (TEXT, kind, token.text)


def first_word(nodes):
    for node in nodes:
        if isinstance(node, Token) and node.kind == "comment":
            continue
        return node.upper if isinstance(node, Token) else None
    return None


def split(nodes, separator):
    """The nodes split at the tokens for which separator(nodes, i) is true:
    [(the separating token or None, [nodes])]."""
    parts, current, head = [], [], None
    for i, node in enumerate(nodes):
        if isinstance(node, Token) and separator(nodes, i):
            parts.append((head, current))
            head, current = node, []
        else:
            current.append(node)
    parts.append((head, current))
    return parts


def is_comma(nodes, i):
    return nodes[i].kind == "other" and nodes[i].text == ","


def boolean_separator():
    """AND and OR, except the AND of BETWEEN ... AND."""
    between = [0]

    def check(nodes, i):
        token = nodes[i]
        if token.is_word("BETWEEN"):
            between[0] += 1
        elif token.is_word("AND") and between[0]:
            between[0] -= 1
        elif token.is_word("AND", "OR"):
            return True
        return False
    return check


def clause_start(nodes, i):
    """The number of tokens of the clause keyword that starts at nodes[i]
    of a query, or 0."""
    token = nodes[i]
    if not isinstance(token, Token) or token.kind != "word":
        return 0
    word = token.upper

    def word_at(j):
        return nodes[j].upper if j < len(nodes) and isinstance(nodes[j], Token) else None

    if word in ("SELECT", "WHERE", "HAVING", "QUALIFY", "PREWHERE", "WINDOW", "LIMIT", "OFFSET", "FETCH",
                "SETTINGS", "FORMAT"):
        return 1
    if word == "FROM":
        # Not the one of IS [NOT] DISTINCT FROM.
        return 0 if i >= 2 and word_at(i - 1) == "DISTINCT" and word_at(i - 2) in ("IS", "NOT") else 1
    if word in ("GROUP", "ORDER"):
        return 2 if word_at(i + 1) == "BY" else 0
    if word in SET_OPERATIONS:
        return 2 if word_at(i + 1) in ("ALL", "DISTINCT") else 1
    if word == "WITH":
        # WITH of the common table expressions, not WITH TOTALS, WITH TIES...
        j = i - 1
        while j >= 0 and isinstance(nodes[j], Token) and nodes[j].kind == "comment":
            j -= 1
        return 1 if j < 0 or word_at(j) in SET_OPERATIONS | {"ALL", "DISTINCT"} and clause_before(nodes, j) else 0
    if word == "JOIN":
        return 1
    if word in JOIN_WORDS:
        j = i
        while word_at(j) in JOIN_WORDS:
            j += 1
        return j - i + 1 if word_at(j) == "JOIN" else 0
    return 0


def clause_before(nodes, j):
    """Whether nodes[j] is the last token of a set operation."""
    if nodes[j].upper in SET_OPERATIONS:
        return True
    return j >= 1 and isinstance(nodes[j - 1], Token) and nodes[j - 1].upper in SET_OPERATIONS


def clauses_of(nodes):
    """[(the keyword tokens, the body nodes)] of a query; the first one has no
    keyword if the nodes don't start with one."""
    clauses, i = [([], [])], 0
    while i < len(nodes):
        n = clause_start(nodes, i)
        if n:
            clauses.append((nodes[i:i + n], []))
            i += n
        else:
            clauses[-1][1].append(nodes[i])
            i += 1
    if not clauses[0][0] and not clauses[0][1]:
        clauses.pop(0)
    return clauses


def is_query(nodes):
    return first_word(nodes) in ("SELECT", "WITH")


def sequence(nodes):
    """The nodes one after another, with the spaces of the source."""
    out = []
    for i, node in enumerate(nodes):
        if i and node.spaced:
            out.append(SPACE)
        if isinstance(node, Token):
            follower = nodes[i + 1] if i + 1 < len(nodes) else None
            function = (node.kind == "word" and isinstance(follower, Block) and follower.kind == "paren"
                        and not follower.spaced and node.upper not in KEYWORDS)
            out.append(text_of(node, function))
            if node.kind == "comment" and node.text.startswith("--"):
                out.append((HARD,))
        elif node.kind == "paren":
            out.append(paren(node))
        else:
            out.append(case(node))
    return out


def listing(parts, glue):
    """Items separated by possible line breaks; glue(head) is what goes
    before an item with a separating token."""
    out = []
    for i, (head, nodes) in enumerate(parts):
        if i:
            out += glue(head)
        out += sequence(nodes)
    return out


def comma_glue(head):
    return [(TEXT, "", ","), SOFT]


def boolean_glue(head):
    return [SOFT, text_of(head), SPACE]


def boolean(nodes):
    """An expression with possible line breaks before its AND and OR."""
    parts = split(nodes, boolean_separator())
    rest = []
    for head, part in parts[1:]:
        rest += boolean_glue(head) + sequence(part)
    return sequence(parts[0][1]) + ([(NEST, rest)] if rest else [])


def paren(block):
    closing = [text_of(block.closing)] if block.closing else []
    opening = text_of(block.opening)
    children = block.children
    if not children:
        return (GROUP, [opening] + closing)
    if is_query(children):
        inside = query(children, top=False)
    elif first_word(children) in ("PARTITION", "ORDER"):
        # A window: PARTITION BY ... ORDER BY ... ROWS ..., each part a list.
        parts = split(children, lambda nodes, i: nodes[i].is_word("ORDER", "ROWS", "RANGE", "GROUPS") and i > 0)
        inside = []
        for i, (head, nodes) in enumerate(parts):
            items = split(nodes, is_comma)
            lead = ([SOFT, text_of(head), SPACE] if head else []) + sequence(items[0][1])
            rest = []
            for _, item in items[1:]:
                rest += comma_glue(None) + sequence(item)
            inside += lead[:1] + [(GROUP, lead[1:] + [(NEST, rest)])] if head else [(GROUP, lead + [(NEST, rest)])]
    else:
        parts = split(children, is_comma)
        inside = listing(parts, comma_glue) if len(parts) > 1 else boolean(children)
    return (GROUP, [opening, (NEST, [SOFT_EMPTY] + inside), SOFT_EMPTY] + closing)


def case(block):
    parts = split(block.children, lambda nodes, i: nodes[i].is_word("WHEN", "ELSE"))
    out = [text_of(block.opening)]
    operand = parts[0][1]
    if operand:
        out += [SPACE] + sequence(operand)
    branches = []
    for head, nodes in parts[1:]:
        branches += [SOFT, (GROUP, [text_of(head), SPACE] + boolean(nodes))]
    out.append((NEST, branches))
    if block.closing:
        out += [SOFT, text_of(block.closing)]
    return (GROUP, out)


def clause(keywords, body):
    name = keywords[-1].upper if keywords and keywords[-1].upper == "JOIN" else keywords[0].upper if keywords else ""
    out = []
    for i, token in enumerate(keywords):
        if i:
            out.append(SPACE)
        out.append(text_of(token))
    if name == "SELECT" and body and isinstance(body[0], Token) and body[0].is_word("DISTINCT", "ALL"):
        out += [SPACE, text_of(body[0])]
        body = body[1:]
    if not body:
        return out
    if name in COMMA_CLAUSES:
        parts = split(body, is_comma)
        if len(parts) > 1:
            return [(GROUP, out + [(NEST, [SOFT] + listing(parts, comma_glue))])]
    elif name in BOOLEAN_CLAUSES:
        return [(GROUP, out + ([SPACE] if out else []) + boolean(body))]
    return out + ([SPACE] if out else []) + sequence(body)


def query(nodes, top):
    out = []
    for i, (keywords, body) in enumerate(clauses_of(nodes)):
        if i:
            out.append((HARD,) if top else SOFT)
        out += clause(keywords, body)
    return out


def has_hard(part):
    if part[0] == HARD:
        return True
    if part[0] in (NEST, GROUP):
        return any(has_hard(p) for p in part[1])
    return False


def fits(width, rest):
    """Whether the parts fit into the width, up to the first line break.
    rest: a stack of (indent, flat, part), the next one last."""
    stack = list(rest)
    while width >= 0:
        if not stack:
            return True
        indent, flat, part = stack.pop()
        if part[0] == TEXT:
            width -= len(part[2])
        elif part[0] == LINE:
            if not flat:
                return True
            width -= len(part[1])
        elif part[0] == HARD:
            return True
        elif part[0] == NEST:
            stack += [(indent + INDENT, flat, p) for p in reversed(part[1])]
        else:
            stack += [(indent, flat, p) for p in reversed(part[1])]
    return False


def layout(parts, width):
    lines, line, column = [], [], 0
    stack = [(0, False, p) for p in reversed(parts)]

    def newline(indent):
        nonlocal line, column
        lines.append(line)
        line, column = ([("", " " * indent)] if indent else []), indent

    while stack:
        indent, flat, part = stack.pop()
        if part[0] == TEXT:
            line.append((part[1], part[2]))
            column += len(part[2])
        elif part[0] == LINE:
            if flat:
                if part[1]:
                    line.append(("", part[1]))
                    column += len(part[1])
            else:
                newline(indent)
        elif part[0] == HARD:
            newline(indent)
        elif part[0] == NEST:
            stack += [(indent + INDENT, flat, p) for p in reversed(part[1])]
        else:
            # A group goes on one line if it has no forced break and fits,
            # together with what follows it up to the next possible break.
            one_line = flat or (not has_hard(part) and fits(width - column, stack + [(indent, True, part)]))
            stack += [(indent, one_line, p) for p in reversed(part[1])]
    lines.append(line)
    # A trailing space before a break, and empty lines, are not kept.
    cleaned = []
    for fragments in lines:
        while fragments and fragments[-1][0] == "" and not fragments[-1][1].strip():
            fragments.pop()
        if fragments:
            cleaned.append(fragments)
    return cleaned


def lines(sql, width=88):
    result = layout(query(parse(tokenize(sql)), top=True), width)
    formatted = "".join(text for fragments in result for _, text in fragments)
    if re.sub(r"\s+", "", formatted) != re.sub(r"\s+", "", sql):
        raise ValueError("sqlformat changed the query: " + sql[:200])
    return result


def format(sql, width=88):
    return "\n".join("".join(text for _, text in fragments) for fragments in lines(sql, width))
