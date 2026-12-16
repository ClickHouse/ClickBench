"""What the HTML report and the presentation share: escaping, the fonts, the
highlighted SQL, tables, and the links into the repository and the sink.

Text that comes from outside (the names of the systems, error messages, the
commentary of the model) is always escaped; the commentary gets one kind of
markup, `code` in backticks.
"""

import base64
import html
import os
import re
import urllib.parse

import model as data
import sqlformat

HERE = os.path.dirname(os.path.abspath(__file__))
SINK = "https://play.clickhouse.com/?user=sink"

FONTS = [("Paper Sans", 400, "PaperSans-Regular.woff2"), ("Paper Sans", 600, "PaperSans-Semibold.woff2"),
         ("Paper Sans", 700, "PaperSans-Bold.woff2"), ("Paper Mono", 400, "PaperMono-Regular.woff2"),
         ("Paper Mono", 600, "PaperMono-Semibold.woff2")]

STATUS_WORDS = {"ok": "correct", "wrong": "wrong result", "error": "error", "timeout": "timeout",
                "unsupported": "unsupported", "unverified": "unverified"}


def esc(s):
    return html.escape("" if s is None else str(s), quote=True)


def inline(text):
    """Escaped text, with `code` in backticks."""
    parts = re.split(r"`([^`\n]+)`", "" if text is None else str(text))
    return "".join(f"<code>{esc(p)}</code>" if i % 2 else esc(p) for i, p in enumerate(parts))


def paragraphs(texts, cls=None):
    attr = f' class="{cls}"' if cls else ""
    return "".join(f"<p{attr}>{inline(t)}</p>" for t in texts or [])


def read(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return f.read()


def fonts_css():
    """The fonts inside the document: it is one file and needs no network."""
    out = []
    for family, weight, name in FONTS:
        with open(os.path.join(HERE, "fonts", name), "rb") as f:
            encoded = base64.b64encode(f.read()).decode()
        out.append(f'@font-face{{font-family:"{family}";font-style:normal;font-weight:{weight};font-display:swap;'
                   f'src:url(data:font/woff2;base64,{encoded}) format("woff2")}}')
    return "\n".join(out)


TOKEN_CLASS = {"keyword": "k", "function": "f", "string": "s", "number": "n", "comment": "c"}


def sql(text, width=84):
    """A query, formatted and highlighted."""
    out = []
    for fragments in sqlformat.lines(text, width):
        out.append("".join(f'<span class="{TOKEN_CLASS[kind]}">{esc(piece)}</span>' if kind in TOKEN_CLASS else esc(piece)
                           for kind, piece in fragments))
    return '<pre class="sql"><code>' + "\n".join(out) + "</code></pre>"


def table(head, rows, cls="", caption=None, foot=None):
    """head: [(title, class)] or titles; rows: lists of cells, a cell is HTML
    or (HTML, class); a row can be a str: a ready <tr>."""
    def cell(tag, c):
        content, c_cls = c if isinstance(c, tuple) else (c, "")
        return f'<{tag}{f" class={chr(34)}{c_cls}{chr(34)}" if c_cls else ""}>{content}</{tag}>'

    parts = [f'<table class="{cls}">' if cls else "<table>"]
    if caption:
        parts.append(f"<caption>{caption}</caption>")
    parts.append("<thead><tr>" + "".join(cell("th", h) for h in head) + "</tr></thead><tbody>")
    for row in rows:
        parts.append(row if isinstance(row, str) else "<tr>" + "".join(cell("td", c) for c in row) + "</tr>")
    parts.append("</tbody>")
    if foot:
        parts.append(f"<tfoot><tr>{foot}</tr></tfoot>")
    parts.append("</table>")
    # A long table may continue on the next page of the print; a short one stays whole.
    return f'<div class="scroll{" long" if len(rows) > 16 else ""}">' + "".join(parts) + "</div>"


def css_string(text):
    """A text as the content of a CSS string: everything but letters and
    digits is written as an escape, so it can end neither the string nor the
    <style> element. The space too: one space after an escape is a part of
    the escape."""
    return "".join(c if c.isascii() and c.isalnum() else f"\\{ord(c):06x}" for c in str(text))


def num(value):
    """A count for a table cell; a dash when there is none."""
    return "–" if value is None else esc(value)


def link(url, text, cls=None):
    """text is HTML: the caller escapes what it puts there."""
    attr = f' class="{cls}"' if cls else ""
    return f'<a href="{esc(url)}"{attr}>{text}</a>'


def repository(path="", commit=None, kind="tree"):
    """A URL in the ClickBench repository; the commit is a hash, or main."""
    if commit is not None and not re.fullmatch(r"[0-9a-f]{7,40}", commit):
        raise ValueError("not a commit")
    return f"{data.REPOSITORY}/{kind}/{commit or 'main'}/{urllib.parse.quote(path)}".rstrip("/")


def sink_url(query):
    return SINK + "&query=" + urllib.parse.quote(query)


# The storage that all the systems of a group can share, as their names have
# it in parentheses, and as a title says it.
SHARED_STORAGE = {"Iceberg": "Iceberg", "Parquet": "Parquet", "Parquet, partitioned": "partitioned Parquet",
                  "Parquet, single": "a single Parquet file", "data lake, partitioned": "a partitioned data lake",
                  "data lake, single": "a single-file data lake"}


# A title is one or two lines of a slide.
MAX_TITLE = 80


def title(m):
    """The title of the documents: the systems and the machines, in words.
    A storage that all the names share is said once: "ClickHouse, DuckDB,
    and Trino on Iceberg", not "ClickHouse (Iceberg), DuckDB (Iceberg), ...".
    When the names make the title too long, they are written without their
    qualifiers, if they still tell the systems apart; a long list is
    counted."""
    names = [m["names"][d] for d in m["order"]]
    machines = data.join_names(mm["machine"] for mm in m["machines"])
    parts = [re.fullmatch(r"(.+) \(([^()]+)\)", name) for name in names]
    storage = ""
    if len(names) > 1 and all(parts) and len({p.group(2) for p in parts}) == 1 and parts[0].group(2) in SHARED_STORAGE:
        storage = f" on {SHARED_STORAGE[parts[0].group(2)]}"
        names = [p.group(1) for p in parts]
    counted = f"{len(names)} analytical database systems{storage} on {machines}"
    if len(names) > 4:
        return counted
    short = [data.short_name(name) for name in names]
    candidates = [names] + ([short] if len(set(short)) == len(short) else [])
    return next((t for t in (f"{data.join_names(c)}{storage} on {machines}" for c in candidates) if len(t) <= MAX_TITLE),
                counted)


def outcome(cell):
    """What a system did on a query, in words with a marker: never by color alone."""
    if cell["outcome"] == "none":
        return '<span class="muted">not run</span>'
    runs = len(cell["runs"])
    counts = {}
    for status in cell["statuses"]:
        counts[status] = counts.get(status, 0) + 1
    if list(counts) == ["ok"]:
        return "correct"
    out = []
    for status in data.STATUSES:
        if counts.get(status):
            word = STATUS_WORDS[status]
            n = "" if counts[status] == runs else f" ({counts[status]} of {runs})"
            out.append(f'<span class="st st-{status}"></span>{word}{n}' if status != "ok" else f"{word}{n}")
    return ", ".join(out)


def one_line(text, limit=260):
    """An error message for a table: the first lines, without color codes."""
    text = re.sub(r"\x1B\[[0-9;]*[A-Za-z]", "", text or "")
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"
