"""The whitepaper as one HTML document: the report for the screen, and with
its print styles the source of the PDF (build.py renders it with WeasyPrint).

  render(m, prose, logs, generated)   the document

m is the model of the group (model.py), prose the commentary (prose.py) or
None for a paper with the measurements only, logs the links to the logs of
the machines: {(directory, machine): {"run": {...}, "cloud": {...}}}.

Every number, table and chart comes from the model. The commentary supplies
paragraphs, which are escaped (page.inline).
"""

import charts
import model as data
import page
from page import esc, inline, link, paragraphs, table


class Doc:
    """Numbers the sections, the figures and the tables, and collects the contents."""

    def __init__(self):
        self.toc = []
        self.section = 0
        self.sub = 0
        self.figures = 0
        self.tables = 0

    def h2(self, anchor, title, numbered=True):
        self.sub = 0
        number = ""
        if numbered:
            self.section += 1
            number = str(self.section)
        self.toc.append({"id": anchor, "number": number, "title": title, "children": []})
        mark = f'<span class="num">{number}</span>' if number else ""
        return f'<h2 id="{anchor}">{mark}{esc(title)}</h2>'

    def h3(self, anchor, title):
        self.sub += 1
        number = f"{self.section}.{self.sub}"
        self.toc[-1]["children"].append({"id": anchor, "number": number, "title": title})
        return f'<h3 id="{anchor}"><span class="num">{number}</span>{esc(title)}</h3>'

    def figure(self, caption, body, note=None):
        if not body:
            return ""
        self.figures += 1
        note = f'<p class="note">{note}</p>' if note else ""
        return (f'<figure><figcaption><b>Figure {self.figures}.</b> {caption}</figcaption>{body}{note}</figure>')

    def caption(self, text):
        self.tables += 1
        return f"<b>Table {self.tables}.</b> {text}"


def machines_of(m, block):
    """block(machine model) for every machine type, under its name if there are several."""
    out = []
    for mm in m["machines"]:
        if len(m["machines"]) > 1:
            out.append(f'<h4 class="machine">{esc(mm["machine"])}</h4>')
        out.append(block(mm))
    return "".join(out)


def bar(value, top, cls=""):
    if value is None or not top:
        return ('<div class="bar"></div>', "barcell")
    return (f'<div class="bar {cls}"><i style="width:{max(100 * value / top, 0.6):.1f}%"></i></div>', "barcell")


def lead(m, prose):
    if prose:
        return inline(prose["headline"])
    first = m["machines"][0]
    ranked = [s for s in first["systems"] if not s["dead"]]
    if not ranked:
        return "No system of the group returned a correct result."
    text = ", ".join(f"{s['name']} {data.ratio(s['geomean'])}" for s in ranked[:5])
    return esc(f"Relative time on {first['machine']}, lower is better: {text}"
               + (f", and {len(ranked) - 5} more." if len(ranked) > 5 else "."))


def facts(m, generated):
    queries = len(m["queries"])
    systems = len(m["order"])
    machines = data.join_names(mm["machine"] for mm in m["machines"])
    rows = [("Group", f'<span class="mono">{esc(m["group"])}</span>'),
            ("Launched", esc(m["date"])),
            ("Systems", str(systems)),
            ("Machine" + ("s" if len(m["machines"]) > 1 else ""), esc(machines)),
            ("Dataset", f"{data.rows_in_words(m['rows'])} rows" if m["rows"] else "–"),
            ("Queries", f"{queries}, each run {esc(m['repeats'])} times" if m["repeats"] else str(queries)),
            ("Published", esc(generated))]
    return '<dl class="facts">' + "".join(f"<div><dt>{k}</dt><dd>{v}</dd></div>" for k, v in rows) + "</dl>"


def ranking_rows(mm, compact=False):
    rows = []
    for s in mm["systems"]:
        within = s["within"][2]
        geomean = "no correct result" if s["dead"] else f"<b>{data.ratio(s['geomean'])}</b>"
        row = [(str(s["rank"]), "rk"), esc(s["name"]), (geomean, "n"),
               (f"{s['counts']['ok']} of {s['executions']}", "n")]
        if not compact:
            row += [(str(s["wins"]), "n"), ("–" if within is None else f"{within:.0%}", "n")]
        row.append((data.seconds(s["total_time"]), "n"))
        rows.append(row)
    for x in mm["missing"]:
        note = "not reported" if x["pending"] else "no result"
        rows.append([("–", "rk"), esc(x["name"]), (f'<span class="muted">{note}</span>', "n")]
                    + [("–", "n")] * (2 if compact else 4))
    return rows


def ranking_table(doc, mm, compact=False):
    head = [("#", "rk"), "System", ("Relative time", "n"), ("Correct runs", "n")]
    if not compact:
        head += [("Fastest on", "n"), ("Within 2× of the best", "n")]
    head.append(("Total time, s", "n"))
    return table(head, ranking_rows(mm, compact),
                 caption=doc.caption(f"The systems on {esc(mm['machine'])}, by the relative time (the geometric mean "
                                     "of the time relative to the best system on every query; lower is better)."))


def abstract(doc, m, prose):
    out = [doc.h2("abstract", "Abstract", numbered=False)]
    if prose:
        out.append(paragraphs(prose["abstract"]))
    else:
        rows = f"{data.rows_in_words(m['rows'])} rows" if m["rows"] else "a random dataset"
        out.append(f"<p>This paper compares {esc(page.title(m))} on {len(m['queries'])} random analytical queries over "
                   f"{rows}, in the group {esc(m['group'][:8])} of Randomized ClickBench. The queries and the data were "
                   "new for this run and the same for every system.</p>")
    out.append(machines_of(m, lambda mm: ranking_table(doc, mm, compact=True)))
    if prose and prose.get("key_findings"):
        out.append('<div class="findings"><h3 class="plain">Key findings</h3><ul>'
                   + "".join(f"<li>{inline(t)}</li>" for t in prose["key_findings"]) + "</ul></div>")
    return "".join(out)


def contents(doc_toc):
    items = []
    for s in doc_toc:
        children = "".join(f'<li><a href="#{c["id"]}"><span class="num">{c["number"]}</span>'
                           f'<span class="t">{esc(c["title"])}</span></a></li>' for c in s["children"])
        items.append(f'<li><a href="#{s["id"]}"><span class="num">{s["number"]}</span>'
                     f'<span class="t">{esc(s["title"])}</span></a>'
                     + (f"<ol>{children}</ol>" if children else "") + "</li>")
    return f'<nav class="toc" id="contents" aria-label="Contents"><h2 class="plain">Contents</h2><ol>{"".join(items)}</ol></nav>'


def version_of(prose, directory):
    v = (prose or {}).get("versions", {}).get(directory)
    return v if v else None


def systems_table(doc, m, prose):
    rows, evidence = [], []
    seen = set()
    for mm in m["machines"]:
        for s in mm["systems"]:
            if s["directory"] in seen:
                continue
            seen.add(s["directory"])
            v = version_of(prose, s["directory"])
            if v:
                evidence.append((s["name"], v["evidence"]))
            translator = s["translator"] or ""
            how = ("as adapted for the reference" if translator.startswith("clickhouse") else
                   f"translated by {esc(translator)}" if translator else "as written")
            path = link(page.repository(s["directory"], s["commit"]), f'<span class="mono">{esc(s["directory"])}</span>')
            rows.append([f"<b>{esc(s['name'])}</b>", path, esc(v["version"]) if v else '<span class="muted">–</span>',
                         esc(", ".join(s["tags"][:4])), "proprietary" if s["proprietary"] else "open source",
                         "yes" if s["tuned"] else "no", how])
        for x in mm["missing"]:
            if x["directory"] in seen:
                continue
            seen.add(x["directory"])
            v = version_of(prose, x["directory"])
            if v:
                evidence.append((x["name"], v["evidence"]))
            path = link(page.repository(x["directory"], m["commit"]), f'<span class="mono">{esc(x["directory"])}</span>')
            rows.append([f"<b>{esc(x['name'])}</b>", path, esc(v["version"]) if v else '<span class="muted">–</span>',
                         '<span class="muted">–</span>', '<span class="muted">–</span>', '<span class="muted">–</span>',
                         '<span class="muted">no result</span>'])
    out = table(["System", "Entry in ClickBench", "Version", "Kind", "License", "Tuned", "Queries"], rows,
                caption=doc.caption("The systems of the group. The entry is the directory of the system in the "
                                    "ClickBench repository, at the commit that its machine ran."))
    if evidence:
        out += ('<p class="note">The versions are read from the install logs of the machines; the lines they come '
                "from:</p><ul class=\"evidence\">"
                + "".join(f"<li>{esc(name)}: <code>{esc(line)}</code></li>" for name, line in evidence) + "</ul>")
    return out


def feature_table(doc, m):
    counts = m["feature_counts"]
    rows = [[esc(title), (str(counts[f]), "n")] for f, title in data.FEATURES.items() if counts.get(f)]
    if not rows:
        return ""
    half = (len(rows) + 1) // 2
    cap = doc.caption("The SQL features of the queries and the number of queries that use each (a query uses several).")
    left = table(["Feature", ("Queries", "n")], rows[:half], cls="narrow")
    right = table(["Feature", ("Queries", "n")], rows[half:], cls="narrow")
    return f'<div class="tablecaption">{cap}</div><div class="columns">{left}{right}</div>'


def task(doc, m, prose):
    g = m["generation"]
    systems = len(m["order"])
    machines = m["machines"]
    out = [doc.h2("task", "What was compared")]
    out.append(
        f"<p>This paper reports one <i>group</i> of Randomized ClickBench, a variant of the "
        f"{link(data.REPOSITORY, 'ClickBench')} benchmark for analytical databases in which the queries and the data "
        f"are new in every run. The group <span class=\"mono\">{esc(m['group'])}</span> was launched on {esc(m['date'])}: "
        f"{systems} system{'s' if systems != 1 else ''} on {esc(data.join_names(mm['machine'] for mm in machines))}, "
        f"each on a machine of its own, with the same {len(m['queries'])} queries and the same dataset"
        + (f" of {data.rows_in_words(m['rows'])} rows" if m["rows"] else "") + ".</p>"
        "<p>Nobody knows the queries or the data before a run, so a system cannot be tuned for them; what is measured "
        "is how a system does on analytical SQL it has not seen. Because the queries change from group to group, the "
        "figures of this paper compare the systems of this group with each other, not with the systems of other groups "
        "or with the main ClickBench.</p>")

    out.append(doc.h3("systems", "Systems"))
    out.append("<p>Every system is installed, started and loaded by its own scripts from the ClickBench repository, "
               "the same ones that the main benchmark runs, with the settings of its entry there.</p>")
    out.append(systems_table(doc, m, prose))

    out.append(doc.h3("hardware", "Hardware"))
    rows = [[f"<b>{esc(mm['machine'])}</b>", esc(mm["description"] or "see the AWS documentation"),
             str(len(mm["systems"]) + len(mm["missing"]))] for mm in machines]
    out.append(table(["Machine type", "Resources", ("Systems", "")], rows,
                     caption=doc.caption("The machine types (AWS EC2).")))
    out.append("<p>Every system runs alone on a new machine with Ubuntu 24.04, a gp3 EBS volume (2 TB by default) and "
               "16 GB of swap. The machine generates the data, runs the system, computes the reference results, sends "
               f"its result and logs, and is terminated. The script is "
               f"{link(page.repository('random/cloud-init.sh.in', m['commit'], 'blob'), '<code>random/cloud-init.sh.in</code>')}.</p>")

    out.append(doc.h3("dataset", "Dataset"))
    out.append(
        "<p>The dataset is the table <code>hits</code> of ClickBench, 105 columns of web analytics data, passed through "
        "<code>clickhouse-obfuscator</code> with the seed of the group"
        + (f", <span class=\"mono\">{esc(m['seed'])}</span>" if m["seed"] else "") + ". The obfuscator keeps the "
        "statistics of every column (the cardinalities, the distributions of the values, the lengths of the strings) "
        "and replaces the values themselves. A value is replaced the same way wherever it occurs, so joins and "
        "groupings by a column keep their meaning.</p>"
        f"<p>Every machine generates the same {data.count(m['rows']) if m['rows'] else ''} rows from the seed"
        + (f" with ClickHouse {esc(m['clickhouse_version'])}" if m["clickhouse_version"] else "")
        + ", and writes them in the format that the system loads in the main benchmark (Parquet, TSV or CSV), with the "
        "names and the layout of the original files.</p>")

    out.append(doc.h3("queries", "Queries"))
    made = ""
    if g.get("model"):
        rejected = g.get("rejected") or {}
        reasons = "; ".join(f"{esc(k)}: {esc(v)}" for k, v in sorted(rejected.items(), key=lambda kv: -kv[1]))
        made = f" The model ({esc(g['model'])}) wrote the candidates"
        if g.get("generated") is not None and g.get("valid") is not None:
            made = (f" The model ({esc(g['model'])}) wrote {esc(g['generated'])} candidates, {esc(g['valid'])} of them "
                    "passed the checks")
        made += (f" (dropped: {reasons})" if reasons else "") + "."
    out.append(
        f"<p>The {len(m['queries'])} queries were written by a language model for this group, from prompts with randomly "
        f"drawn parameters: a persona, the SQL features to use, the columns to prefer.{made} A candidate is dropped if "
        "it is not a single <code>SELECT</code> with <code>ORDER BY</code>, fails or runs too long on a sample of the "
        "data, returns no rows or more than 100, or returns different results with different numbers of threads (its "
        "result is not fully determined). The final set is sampled from the valid candidates so that the features are "
        "covered evenly.</p>")
    out.append(feature_table(doc, m))
    out.append(
        "<p>The queries are written in portable SQL. For a system with a dialect of its own, the model translates "
        "them; it learns the dialect from the entry of the system in ClickBench, where the 43 standard queries are "
        "written for it. A query that a system cannot express counts as a failure of the system. Every query is "
        f"printed in {link('#details', 'section ' + '4')}; the translations are in the results file "
        f"({link('#logs', 'section 5')}).</p>")

    out.append(doc.h3("procedure", "Procedure"))
    out.append(
        "<ol class=\"steps\">"
        "<li>The system is installed and started.</li>"
        "<li>The dataset is generated and written in the format of the system.</li>"
        "<li>The system loads the data with its own load script; this is the <i>load time</i>. It is restarted "
        "after the load, as in the main benchmark.</li>"
        f"<li>Every query runs {esc(m['repeats'])} times. The executions are ordered pseudorandomly, in the same order on "
        f"every system, and handed to {esc(m['parallel'])} concurrent workers, so {esc(m['parallel'])} queries run at once. An "
        f"execution has {esc(m['query_timeout'])} s. There are no separate cold and hot runs. A system that stops "
        "answering is restarted, and the restart is counted.</li>"
        "<li>The system is stopped. ClickHouse computes the reference results on the same data, and every output of "
        "the system is compared with them.</li>"
        "<li>The machine sends the result and its logs to a public database, and is terminated.</li>"
        "</ol>")

    out.append(doc.h3("validation", "Validation of the results"))
    out.append(
        "<p>The reference results are computed by ClickHouse"
        + (f" {esc(m['clickhouse_version'])}" if m["clickhouse_version"] else "")
        + " with the settings that select the standard SQL semantics (<code>NULL</code> from outer joins and from "
        "aggregates over no rows, distinct set operations). The outputs of the systems come in many formats, so the "
        "comparison does not parse them: it looks for the values of the reference, cell by cell and in order, in the "
        "output, and tolerates other notations of numbers, the precision of floating point numbers, and differences "
        "of quoting. An execution is <i>correct</i>, <i>wrong</i> (the output differs from the reference), an "
        "<i>error</i>, a <i>timeout</i>, <i>unsupported</i> (the query has no translation for the system), or "
        "<i>unverified</i> (there is no reference result to compare with).</p>")

    out.append(doc.h3("metrics", "Metrics"))
    out.append(
        "<p>The systems of a machine type are ranked by the <b>relative time</b>, a geometric mean as on the "
        "ClickBench page:</p>"
        "<ol class=\"steps\">"
        "<li>For every system and query, take the average time of its runs. A failed run (a wrong result, an error, a "
        "timeout, an unsupported query) counts as 5 times the slowest correct run of that query in the group.</li>"
        "<li>Divide by the average of the best system on the query: <span class=\"formula\">(0.01 + t) / "
        "(0.01 + t<sub>best</sub>)</span>, in seconds. The constant keeps very short queries from dominating. "
        "A query on which every system fails is left out.</li>"
        "<li>Take the geometric mean of these ratios over the queries. 1.00 means the best on every query; lower is "
        "better.</li>"
        "</ol>"
        "<p>The <b>total time</b> is the wall clock time of all executions with the concurrent workers. The times of "
        f"a query are measured by the benchmark around the call of the system, with {esc(m['parallel'])} queries running "
        "at once, so they include the contention between them.</p>")
    return "".join(out)


def outcomes_table(doc, mm):
    rows = []
    for s in mm["systems"]:
        c = s["counts"]
        rows.append([esc(s["name"]), (charts.segments(c, s["executions"]), "segcell"), (page.num(c["ok"]), "n"),
                     (page.num(c["wrong"]), "n"), (page.num(c["error"]), "n"), (page.num(c["timeout"]), "n"),
                     (page.num(c["unsupported"]), "n"), (page.num(c["unverified"]), "n"), (page.num(s["restarts"]), "n")])
    for x in mm["missing"]:
        rows.append([esc(x["name"]), ('<span class="muted">no result</span>', "")] + [("–", "n")] * 7)
    return table(["System", "Runs", ("Correct", "n"), ("Wrong", "n"), ("Error", "n"), ("Timeout", "n"),
                  ("Unsupported", "n"), ("Unverified", "n"), ("Restarts", "n")], rows,
                 caption=doc.caption(f"The outcomes of the executions on {esc(mm['machine'])}, and the number of times "
                                     "the system had to be restarted."))


def load_table(doc, mm, rows_count):
    systems = mm["systems"]
    top_load = max((s["load_time"] or 0 for s in systems), default=0)
    top_size = max((s["data_size"] or 0 for s in systems if isinstance(s["data_size"], (int, float))), default=0)
    rows = []
    for s in systems:
        size = s["data_size"] if isinstance(s["data_size"], (int, float)) else None
        per_row = f"{size / rows_count:.1f}" if size and rows_count else "–"
        rows.append([esc(s["name"]), (data.seconds(s["load_time"]), "n"), bar(s["load_time"], top_load),
                     (data.size(size), "n"), bar(size, top_size), (per_row, "n")])
    return table(["System", ("Load time, s", "n"), ("", "barcell"), ("Data size", "n"), ("", "barcell"),
                  ("Bytes per row", "n")], rows,
                 caption=doc.caption(f"The time of the load and the size of the data after it, on {esc(mm['machine'])}."))


def production_table(doc, mm, names):
    verdicts = mm["production"]
    if not verdicts:
        return ""
    rows, reasons = [], []
    for v in verdicts:
        name = names.get(v["directory"], v["directory"])
        gap = lambda x: "–" if x is None else data.ratio(x)  # noqa: E731
        rows.append([esc(name), esc(v.get("category") or "–"), (page.num(v.get("restarts")), "n"),
                     (page.num(v.get("crashed")), "n"), (page.num(v.get("timeouts")), "n"),
                     (gap(v.get("random_gap")), "n"), (gap(v.get("standard_gap")), "n"), (gap(v.get("widening")), "n"),
                     f"<b>{esc(v['level'])}</b>" if v.get("level") else '<span class="muted">not assessed</span>'])
        if v.get("reasons"):
            reasons.append(f"<li>{esc(name)}: {esc('; '.join(v['reasons']))}.</li>")
    out = table(["System", "Category", ("Restarts", "n"), ("Lost the server", "n"), ("Timeouts", "n"),
                 ("Gap, random", "n"), ("Gap, standard", "n"), ("Widening", "n"), "Requirements passed"], rows,
                caption=doc.caption(f"The requirements of the ClickBench categories that depend on changed queries, on "
                                    f"{esc(mm['machine'])}. {esc(data.baseline_note(verdicts, names))}"))
    if reasons:
        out += f'<ul class="reasons">{"".join(reasons)}</ul>'
    return out


def summary(doc, m, prose):
    out = [doc.h2("summary", "Summary results")]

    out.append(doc.h3("ranking", "Ranking"))

    def ranking(mm):
        chart = doc.figure(f"The relative time on {esc(mm['machine'])}: the geometric mean of the time relative to the "
                           "best system on every query. Lower is better.", charts.ranking(mm))
        return chart + ranking_table(doc, mm)
    out.append(machines_of(m, ranking))
    if prose:
        out.append(paragraphs(prose["summary"]))
    out.append('<p class="note">Fastest on: the number of queries on which the system has the lowest time. Within 2× '
               "of the best: the share of the queries that the system answers correctly in at most twice the time of "
               "the best system.</p>")

    out.append(doc.h3("correctness", "Correctness and stability"))
    out.append(machines_of(m, lambda mm: outcomes_table(doc, mm)))
    out.append(charts.status_legend(["ok", "wrong", "error", "timeout", "unsupported", "unverified"]))

    out.append(doc.h3("load", "Load and storage"))
    out.append(machines_of(m, lambda mm: load_table(doc, mm, m["rows"])))

    if any(mm["production"] for mm in m["machines"]):
        out.append(doc.h3("requirements", "Category requirements"))
        out.append(
            "<p>ClickBench sorts the systems into categories. Two requirements of its Production category are about "
            "queries that the system has not seen: changed queries must not lead to crashes or deadlocks, and must not "
            "widen the gap to ClickHouse by more than two times. The Challenger category allows a widening of ten "
            "times and does not count timeouts. The <i>gap</i> is the geometric mean of the time of the system over "
            "the time of ClickHouse, on the random queries of this group and on the 43 standard queries of the main "
            "benchmark; the <i>widening</i> is the first over the second. A group without the entry "
            "<code>clickhouse</code> is compared with its only other entry of ClickHouse; without a gap to compare, "
            "the requirements are not assessed.</p>")
        out.append(machines_of(m, lambda mm: production_table(doc, mm, m["names"])))
    return "".join(out)


def pair_matrix(doc, mm):
    systems = [s for s in mm["systems"] if not s["dead"]]
    if len(systems) < 2:
        return ""
    wins = {}
    for p in mm["pairs"]:
        wins[(p["a"], p["b"])] = p["a_faster"]
        wins[(p["b"], p["a"])] = p["b_faster"]
    head = ["System"] + [(str(s["rank"]), "n") for s in systems]
    rows = []
    for a in systems:
        row = [f'<span class="rank">{a["rank"]}</span> {esc(a["name"])}']
        for b in systems:
            row.append(("·" if a is b else str(wins.get((a["directory"], b["directory"]), "–")), "n"))
        rows.append(row)
    return table(head, rows, cls="matrix",
                 caption=doc.caption(f"Head to head on {esc(mm['machine'])}: the number of queries on which the system "
                                     "of the row is faster than the system of the column (the columns are numbered "
                                     "as the rows)."))


def feature_matrix(doc, mm):
    systems = [s for s in mm["systems"] if not s["dead"]]
    if not mm["features"] or not systems:
        return ""
    if len(systems) > 9:
        systems = systems[:9]
    rows = []
    for f in mm["features"]:
        values = {s["directory"]: f["geomeans"].get(s["directory"]) for s in systems}
        best = min((v for v in values.values() if v is not None), default=None)
        row = [esc(f["title"]), (str(f["queries"]), "n")]
        for s in systems:
            v = values[s["directory"]]
            text = data.ratio(v)
            row.append((f"<b>{text}</b>" if v is not None and v == best else text, "n"))
        rows.append(row)
    note = " The first nine systems of the ranking are shown." if len(mm["systems"]) > 9 else ""
    return table(["Feature", ("Queries", "n")] + [(esc(charts.shorten(s["name"], 14)), "n") for s in systems], rows,
                 cls="features",
                 caption=doc.caption(f"The relative time on {esc(mm['machine'])} over the queries that use a feature "
                                     f"(features with three queries or more). The best of a row is bold.{note}"))


def failure_table(doc, mm):
    rows = []
    for s in mm["systems"]:
        kinds = s["failure_kinds"]
        for k in kinds[:4]:
            ids = ", ".join(link(f"#{q}", esc(q)) for q in k["queries"][:6]) + (" …" if len(k["queries"]) > 6 else "")
            rows.append([esc(s["name"]), f'<span class="st st-{k["status"]}"></span>{page.STATUS_WORDS[k["status"]]}',
                         (str(k["runs"]), "n"), ids,
                         f'<span class="message">{esc(page.one_line(k["detail"], 200)) or "–"}</span>'])
        if len(kinds) > 4:
            more = sum(k["runs"] for k in kinds[4:])
            rows.append([esc(s["name"]), '<span class="muted">other messages</span>', (str(more), "n"),
                         f'<span class="muted">{len(kinds) - 4} more kinds</span>', ""])
    if not rows:
        return ""
    return table(["System", "Outcome", ("Runs", "n"), "Queries", "Message"], rows, cls="failures",
                 caption=doc.caption(f"The failed executions on {esc(mm['machine'])}, by the kind of the failure and "
                                     "the message (numbers in a message replaced, to group the repeats)."))


def missing_list(mm):
    if not mm["missing"]:
        return ""
    items = []
    for x in mm["missing"]:
        what = ("its machine has not reported a result or a log." if x["pending"] else
                "no result. The last error of its log: " + f'<span class="message">{esc(page.one_line(x["error"], 420))}</span>')
        items.append(f"<li><b>{esc(x['name'])}</b> on {esc(mm['machine'])}: {what}</li>")
    return f'<ul class="missing">{"".join(items)}</ul>'


def times_line(mm, qid):
    parts = []
    for s in mm["systems"]:
        cell = s["cells"][qid]
        if cell["outcome"] == "none":
            continue
        value = f"{data.seconds(cell['average'])} s" if cell["average"] is not None else "failed"
        if cell["outcome"] == "partial":
            value += " (some runs failed)"
        parts.append(f"{esc(s['name'])} <b>{value}</b>")
    return " · ".join(parts)


def analysis(doc, m, prose):
    out = [doc.h2("analysis", "Analysis")]

    out.append(doc.h3("profile", "How far apart the systems are"))
    out.append("<p>The relative time is one number for a system. The figure below shows what is behind it: for every "
               "system, the share of the queries that it answers correctly within a factor of the best time on the "
               "query. A curve that rises early is close to the best on most queries; a curve that ends below 100% "
               "has queries without a correct result.</p>")
    out.append(machines_of(m, lambda mm: doc.figure(
        f"The share of the queries answered correctly within a factor of the best time, on {esc(mm['machine'])}. "
        "The horizontal axis is logarithmic.", charts.profile(mm))))
    if prose:
        out.append(paragraphs(prose["patterns"]))

    out.append(doc.h3("heatmap", "Every query on every system"))
    out.append(machines_of(m, lambda mm: doc.figure(
        f"The time of every query relative to the best system on it, on {esc(mm['machine'])}: one column per query, "
        "darker is slower. A cell leads to the details of the query.", charts.heatmap(mm, m["queries"]))))
    out.append(charts.heatmap_legend())

    if any(mm["features"] for mm in m["machines"]):
        out.append(doc.h3("features", "By the feature of the query"))
        out.append(machines_of(m, lambda mm: feature_matrix(doc, mm)))

    out.append(doc.h3("by-system", "System by system"))
    seen = set()
    for directory in m["order"]:
        if directory in seen:
            continue
        seen.add(directory)
        out.append(f'<h4>{esc(m["names"][directory])}</h4>')
        lines = []
        for mm in m["machines"]:
            s = next((s for s in mm["systems"] if s["directory"] == directory), None)
            where = f" on {esc(mm['machine'])}" if len(m["machines"]) > 1 else ""
            if s is None:
                if any(x["directory"] == directory for x in mm["missing"]):
                    lines.append(f"No result{where}.")
                continue
            if s["dead"]:
                lines.append(f"No correct result{where}: {s['failures']} of {s['executions']} runs failed.")
                continue
            lines.append(f"Rank {s['rank']} of {len(mm['systems'])}{where} · relative time {data.ratio(s['geomean'])} · "
                         f"fastest on {s['wins']} of {mm['usable']} queries · {s['counts']['ok']} of {s['executions']} "
                         "runs correct")
        out.append("".join(f'<p class="statline">{line}</p>' for line in lines))
        if prose and prose["systems"].get(directory):
            out.append(f"<p>{inline(prose['systems'][directory])}</p>")
    out.append(machines_of(m, lambda mm: pair_matrix(doc, mm)))

    if prose and prose.get("notable_queries"):
        out.append(doc.h3("notable", "Notable queries"))
        ids = {q["id"]: q for q in m["queries"]}
        for item in prose["notable_queries"]:
            if item["id"] not in ids:
                continue
            out.append(f'<div class="notable"><h4>{link("#" + item["id"], esc(item["id"]), "qid")} {inline(item["title"])}</h4>'
                       f"<p>{inline(item['comment'])}</p>"
                       + "".join(f'<p class="statline">{("<span class=muted>" + esc(mm["machine"]) + ":</span> ") if len(m["machines"]) > 1 else ""}'
                                 f"{times_line(mm, item['id'])}</p>" for mm in m["machines"]) + "</div>")

    failures = any(s["failures"] for mm in m["machines"] for s in mm["systems"]) or any(mm["missing"] for mm in m["machines"])
    if failures:
        out.append(doc.h3("failures", "Failures"))
        if prose:
            out.append(paragraphs(prose["failures"]))
        out.append("".join(missing_list(mm) for mm in m["machines"]))
        out.append(machines_of(m, lambda mm: failure_table(doc, mm)))
    return "".join(out)


def query_table(mm, qid, repeats):
    info = mm["queries"][qid]
    slowest = max((s["cells"][qid]["average"] or 0 for s in mm["systems"]), default=0)
    rows = []
    for s in sorted(mm["systems"], key=lambda s: (s["cells"][qid]["score"] is None, s["cells"][qid]["score"] or 0)):
        cell = s["cells"][qid]
        runs = " · ".join(data.seconds(r["time"]) if r["status"] not in data.FAILED else
                          f'<span class="failed">{page.STATUS_WORDS[r["status"]].split()[0]}</span>' for r in cell["runs"])
        best = info["winner"] == s["directory"] and cell["outcome"] == "ok"
        average = data.seconds(cell["average"])
        ratio = "–" if cell["ratio"] is None or cell["average"] is None else data.ratio(cell["ratio"])
        if cell["average"] is None and cell["ratio"] is not None:
            ratio = f'<span class="muted" title="A failure counts as 5 times the slowest correct run">({data.ratio(cell["ratio"])})</span>'
        rows.append([esc(s["name"]), page.outcome(cell), (f"<b>{average}</b>" if best else average, "n"),
                     (ratio, "n"), bar(cell["average"], slowest, "fail" if cell["failed"] else ""), (runs, "runs")])
        if cell["failed"] and cell["detail"]:
            rows.append(f'<tr class="detail"><td></td><td colspan="5"><span class="message">'
                        f'{esc(page.one_line(cell["detail"]))}</span></td></tr>')
    return table(["System", "Result", ("Average, s", "n"), ("× best", "n"), ("", "barcell"), (f"Runs, s", "runs")], rows,
                 cls="qt")


def details(doc, m, prose):
    notable = {q["id"]: q for q in (prose or {}).get("notable_queries", []) if isinstance(q, dict)}
    out = [doc.h2("details", "Detailed results by query")]
    out.append(
        "<p>Every query of the group, as it was written (the systems with a dialect of their own ran a translation), "
        "with the result of every system: the outcome, the average time of the correct runs, its ratio to the best "
        "system, and the time of every run. The systems are in the order of their time on the query. A ratio in "
        "parentheses belongs to a failure, which counts as 5 times the slowest correct run of the query.</p>")
    index = "".join(link(f"#{q['id']}", esc(q["id"][1:])) for q in m["queries"])
    out.append(f'<nav class="qindex" aria-label="Queries">{index}</nav>')
    for q in m["queries"]:
        tags = "".join(f"<li>{esc(data.FEATURES.get(f, f))}</li>" for f in q.get("features") or [])
        out.append(f'<section class="query" id="{esc(q["id"])}"><header><h3 class="plain"><span class="qid">{esc(q["id"])}</span> '
                   f'{esc(q.get("description") or "")}</h3><ul class="tags">{tags}</ul></header>')
        out.append(page.sql(q["sql"]))
        if q["id"] in notable:
            out.append(f'<p class="comment"><b>{inline(notable[q["id"]]["title"])}.</b> {inline(notable[q["id"]]["comment"])}</p>')
        for mm in m["machines"]:
            if len(m["machines"]) > 1:
                out.append(f'<h4 class="machine">{esc(mm["machine"])}</h4>')
            out.append(query_table(mm, q["id"], m["repeats"]))
        out.append("</section>")
    return "".join(out)


def logs_section(doc, m, logs):
    out = [doc.h2("logs", "Logs and data")]
    results = page.repository(m["results_path"], kind="blob")
    out.append(
        f"<p>The results of the group are one file in the ClickBench repository, "
        f"{link(results, '<code>' + esc(m['results_path']) + '</code>')}: the parameters, the queries, the translation "
        "of every query for every system, and every execution with its status, its time, the error message and, for a "
        "wrong result, the beginning of the output. This paper is computed from that file.</p>"
        + (f"<p>The group was launched by a {link(m['launch_url'], 'run of the launcher workflow')}, which keeps the "
           "queries, their translations and the log of their generation as an artifact.</p>"
           if m["launch_url"] else "")
        + f"<p>Every machine sends two logs to a public ClickHouse database (<code>sink.data</code> on "
        "play.clickhouse.com): the log of the run, with the output of the install and load scripts of the system, and "
        "the log of the machine (cloud-init). The links below read them from that database.</p>")
    rows = []
    for mm in m["machines"]:
        for s in mm["systems"] + mm["missing"]:
            entry = (logs or {}).get((s["directory"], mm["machine"]), {})
            run, cloud = entry.get("run"), entry.get("cloud")
            status = "–"
            if run and run.get("exit") is not None:
                status = f"exit status {run['exit']}" + (f", {data.count(run['seconds'])} s" if run.get("seconds") else "")
            rows.append([esc(s["name"]), esc(mm["machine"]),
                         link(run["url"], "run log") if run else '<span class="muted">not in the database</span>',
                         link(cloud["url"], "machine log") if cloud else '<span class="muted">–</span>',
                         esc(run["time"]) if run else "–", status])
    out.append(table(["System", "Machine", "Run", "Machine", "Received, UTC", "The run on the machine"], rows,
                     caption=doc.caption("The logs of the machines.")))
    out.append(
        "<p>The database is open for reading. The results of the group, as the machines sent them:</p>"
        '<pre class="code"><code>'
        + esc(f"curl 'https://play.clickhouse.com/?user=sink' --data-binary \"\n"
              f"    SELECT content FROM sink.data\n"
              f"    WHERE JSONExtractString(content, 'kind') = 'random-benchmark'\n"
              f"      AND JSONExtractString(content, 'group') = '{m['group']}'\n"
              f"    FORMAT RawBLOB\"")
        + "</code></pre>")
    return "".join(out)


def reproduce(doc, m):
    first = m["machines"][0]
    example = (first["systems"] or first["missing"])[0]
    commit = example.get("commit") or m["commit"] or "main"
    out = [doc.h2("reproduce", "How to reproduce")]
    out.append(
        "<p>Everything needed to repeat a run is public: the benchmark is in the "
        f"{link(data.REPOSITORY, 'ClickBench repository')} (the directory "
        f"{link(page.repository('random', m['commit']), '<code>random</code>')}; its "
        f"{link(page.repository('random/README.md', m['commit'], 'blob'), 'README')} describes the method), the queries "
        "and their translations are in the results file, and the data is generated from the seed.</p>")
    out.append(doc.h3("reproduce-system", "One system of this group"))
    out.append(
        f"<p>On a new machine of the same type (Ubuntu 24.04, about 2 TB of disk for {data.rows_in_words(m['rows']) if m['rows'] else 'the'} "
        f"rows), for example for {esc(example['name'])}:</p>"
        '<pre class="code"><code>'
        + esc("sudo apt-get update && sudo apt-get install -y wget curl git jq python3 zstd\n"
              "git clone https://github.com/ClickHouse/ClickBench.git && cd ClickBench\n\n"
              "# The queries of the group and their translation for the system, from the results file.\n"
              f"RESULTS={m['results_path']}\n"
              f"python3 random/lib/payload.py restore $RESULTS {example['directory']} ~/payload\n\n"
              "# The code that the machine of the group ran.\n"
              f"git checkout {commit}\n\n"
              f"export RANDOM_SEED={m['seed']} RANDOM_ROWS={m['rows']}\n"
              f"export RANDOM_CLICKHOUSE_VERSION={m['clickhouse_version']}\n"
              f"export RANDOM_PARALLEL_QUERIES={m['parallel']} RANDOM_REPEATS={m['repeats']} "
              f"RANDOM_QUERY_TIMEOUT={m['query_timeout']}\n"
              f"sudo -E random/lib/run-system.sh {example['directory']} ~/payload /random-work")
        + "</code></pre>"
        "<p>The script installs the system, generates the data, loads it, runs the queries, computes the reference and "
        "validates the outputs. It writes <code>/random-work/result.json</code>, with the same fields as the entry of "
        "the system in the results file. The directory names of the other systems are in "
        f"{link('#systems', 'section 1.1')}; a system whose machine ran another commit is checked out at that commit.</p>")
    out.append(doc.h3("reproduce-group", "A new group"))
    systems = " ".join(m["order"])
    machines = " ".join(mm["machine"] for mm in m["machines"])
    out.append(
        "<p>A new group takes new random queries and a new dataset, so its figures differ from the ones of this paper; "
        "what should repeat is the picture. With AWS credentials and a key for the language model:</p>"
        '<pre class="code"><code>'
        + esc(f"SYSTEMS=\"{systems}\" \\\n  MACHINES=\"{machines}\" RANDOM_ROWS={m['rows']} random/launch.sh")
        + "</code></pre>"
        "<p>In the repository itself, the workflow <i>Run the randomized benchmark</i> does this, the results are "
        "collected every hour into <code>random/results</code>, and a paper like this one is made when the group is "
        "finished.</p>")
    return "".join(out)


def limitations(doc, m, prose):
    out = [doc.h2("limitations", "Limitations and disclosure")]
    items = [
        "This is one run of one set of random queries. Another group has other queries and other data, and its "
        "figures differ. Small differences between the systems should not be read as a ranking.",
        "The queries were written, and for most systems translated, by a language model. A translation is correct "
        "SQL for the system, but it may not be the way an expert of that system would write the query. A query that "
        "the model could not translate counts against the system.",
        "The reference results come from ClickHouse, which is also one of the systems that are compared. A query "
        "whose result is not determined by the SQL standard is dropped when it is generated, but a difference of "
        "semantics that the checks did not catch would count as a wrong result of the other system.",
        f"The systems run {m['parallel']} queries at once, with the settings of their ClickBench entries, on one "
        "machine. The results say nothing about other levels of concurrency, tuned configurations or clusters.",
        "A failure is a result: a system that cannot load the data or loses the server during the run is not run "
        "again with other settings.",
    ]
    if prose:
        items = list(prose["caveats"]) + items
    out.append("<ul>" + "".join(f"<li>{inline(t)}</li>" for t in items) + "</ul>")
    out.append(
        "<p><b>Disclosure.</b> ClickBench, including this randomized variant, is developed and run by ClickHouse, the "
        "company behind one of the compared systems. The method, the code, the queries, the results and the logs are "
        "public so that the comparison can be checked and repeated by anyone.</p>")
    if prose:
        out.append(
            f"<p><b>How this paper was written.</b> The tables, the charts and the figures in them are computed from "
            f"the results by a program. The abstract and the commentary were written by a language model "
            f"({esc(prose.get('model') or 'unknown')}) from the same results, and checked by the program before "
            "publication: every query and system it names exists, and every figure it cites appears in the measurements. "
            "The explanations of why a system is fast or slow on a query are the reading of the model: the benchmark "
            "records times and errors, not query plans."
            + (f" The finished text was then proofread by a language model ({esc(m['proofread'])}), which can word a "
               "paragraph again with the words and the figures it has; the program refuses a correction that brings "
               "in a figure, a name or a word that the paragraph did not have, apart from words such as \u201cand\u201d "
               "or \u201cof\u201d." if m.get("proofread") else "") + "</p>")
    return "".join(out)


def about(doc, m, generated):
    out = [doc.h2("about", "About ClickBench", numbered=False)]
    out.append(
        f"<p>{link(data.REPOSITORY, 'ClickBench')} is an open-source benchmark for analytical databases, with the "
        f"results of more than a hundred systems at {link('https://benchmark.clickhouse.com/', 'benchmark.clickhouse.com')}. "
        "Randomized ClickBench is its variant that cannot be overfitted: new queries and new data in every run. The "
        f"source code of the benchmark and of this paper is in the repository, {link(data.REPOSITORY, esc(data.REPOSITORY))}, "
        "under the directory <code>random</code>.</p>"
        f'<p class="note">Group {esc(m["group"])}, launched on {esc(m["date"])}. This document was generated on '
        f"{esc(generated)} by <code>random/whitepaper</code>. Typefaces: Source Sans 3 and Source Code Pro by Adobe, "
        "under the SIL Open Font License 1.1, as subsets.</p>")
    return "".join(out)


SCRIPT = """
document.addEventListener('click', function (e) {
  var a = e.target.closest ? e.target.closest('a') : null;
  if (!a) return;
  var href = a.getAttribute('href') || (a.href && a.href.baseVal) || '';
  if (href.charAt(0) !== '#') return;
  var target = document.getElementById(href.slice(1));
  if (!target) return;
  e.preventDefault();
  target.scrollIntoView();
  // A host that keeps its own state in the fragment of the address (pastila.nl) must keep it.
  if (!/pastila/.test(location.hostname)) { try { history.replaceState(null, '', href); } catch (err) {} }
});
"""


def render(m, prose, logs, generated):
    doc = Doc()
    front = abstract(doc, m, prose)
    body = [task(doc, m, prose), summary(doc, m, prose), analysis(doc, m, prose),
            details(doc, m, prose), logs_section(doc, m, logs), reproduce(doc, m), limitations(doc, m, prose),
            about(doc, m, generated)]
    title = page.title(m)
    running = f"Randomized ClickBench · group {m['group'][:8]} · {m['date']}"
    css = page.fonts_css() + page.read("paper.css").replace("@RUNNING@", page.css_string(running))
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)} – Randomized ClickBench whitepaper</title>
<meta name="description" content="{esc(running)}">
<meta name="author" content="ClickBench">
<meta name="generator" content="ClickBench random/whitepaper">
<meta name="dcterms.created" content="{esc(generated)}">
<link id="icon" rel="icon" href="data:,">
<style>
{css}
</style>
</head>
<body>
<header class="masthead"><div class="wrap"><a class="brand" href="{data.REPOSITORY}">ClickBench</a>
<span class="product">Randomized benchmark</span><span class="kind">Whitepaper</span></div></header>
<div class="wrap">
<div class="cover">
<div class="meta">{facts(m, generated)}</div>
<div class="head">
<p class="kicker">Randomized ClickBench · Group {esc(m['group'][:8])}</p>
<h1>{esc(title)}</h1>
<p class="lead">{lead(m, prose)}</p>
<div class="strip">{facts(m, generated)}</div>
{front}
</div>
</div>
<div class="layout">
{contents(doc.toc)}
<main>
{''.join(body)}
</main>
</div>
</div>
<script>{SCRIPT}</script>
</body>
</html>
"""
