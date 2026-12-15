"""The whitepaper as a presentation: one HTML file with slides of a fixed
size (1280 x 720), scaled to the window.

  render(m, prose, logs, generated)   the document

Arrow keys, Space, Page Up and Page Down, Home and End, a click on the
right or the left side of a slide, or a swipe change the slide; F is full
screen. Printing gives one slide per page. The address of the page is not
touched, so the file also works where the host keeps its own state in the
fragment of the address (pastila.nl).

The slides take the numbers and the charts from the model (model.py), and
from the commentary (prose.py) its short forms only: the headline, the key
findings, the notable queries and the caveats.
"""

import charts
import model as data
import page
from page import esc, inline, table

WIDTH = 1136


def chart(svg):
    """A chart that fills the room it gets, aligned to the left."""
    return svg.replace('<svg class="chart"', '<svg class="chart" preserveAspectRatio="xMinYMin meet"', 1)


def big_bars(rows, label, width=WIDTH, room=420):
    """Bars drawn at the size of a slide: as tall as the room allows."""
    row = max(18, min(46, room / max(len(rows), 1)))
    size = max(11, min(22, row * 0.6))
    return charts.bars(rows, label, width=width, size=size, row_height=row, thickness=row * 0.6)


def slide(title, body, kicker="", cls=""):
    kicker = f'<p class="kicker">{esc(kicker)}</p>' if kicker else ""
    return (f'<section class="slide {cls}"><header>{kicker}<h2>{esc(title)}</h2></header>'
            f'<div class="body">{body}</div></section>')


def where(m, mm):
    return mm["machine"] if len(m["machines"]) > 1 else ""


def title_slide(m, prose, generated):
    first = m["machines"][0]
    ranked = [s for s in first["systems"] if not s["dead"]]
    if prose:
        lead = inline(prose["headline"])
    elif not ranked:
        lead = "No system of the group returned a correct result."
    else:
        lead = esc("Relative time, lower is better: " + ", ".join(f"{s['name']} {data.ratio(s['geomean'])}" for s in ranked[:5]))
    facts = [("Launched", m["date"]), ("Systems", len(m["order"])),
             ("Machine", data.join_names(mm["machine"] for mm in m["machines"])),
             ("Dataset", f"{data.rows_in_words(m['rows'])} rows" if m["rows"] else "–"),
             ("Queries", f"{len(m['queries'])} × {m['repeats']} runs")]
    return (f'<section class="slide cover"><div class="band"><span class="brand">ClickBench</span>'
            f'<span>Randomized benchmark</span><span class="kind">Whitepaper</span></div>'
            f'<div class="body"><p class="kicker">Randomized ClickBench · Group {esc(m["group"][:8])}</p>'
            f'<h1>{esc(page.title(m))}</h1><p class="lead">{lead}</p>'
            f'<dl class="facts">{"".join(f"<div><dt>{k}</dt><dd>{esc(v)}</dd></div>" for k, v in facts)}</dl>'
            f"</div></section>")


def results_slide(m, mm):
    ranked = [s for s in mm["systems"] if not s["dead"]]
    shown = ranked[:4]
    tiles = "".join(
        f'<div class="tile"><div class="rank">{s["rank"]}</div><div class="name">{esc(s["name"])}</div>'
        f'<div class="value">{data.ratio(s["geomean"])}</div>'
        f'<div class="sub">{s["counts"]["ok"]} of {s["executions"]} runs correct<br>fastest on {s["wins"]} of '
        f'{mm["usable"]} queries</div></div>' for s in shown)
    notes = []
    if len(ranked) > len(shown):
        notes.append("Then: " + ", ".join(f"{s['name']} {data.ratio(s['geomean'])}" for s in ranked[len(shown):]) + ".")
    dead = [s["name"] for s in mm["systems"] if s["dead"]]
    if dead:
        notes.append("No correct result: " + data.join_names(dead) + ".")
    gone = [x["name"] for x in mm["missing"]]
    if gone:
        notes.append("No result: " + data.join_names(gone) + ".")
    body = (f'<div class="tiles n{len(shown)}">{tiles}</div>'
            '<p class="caption">Relative time: the geometric mean, over the queries, of the time relative to the best '
            "system on the query. 1.00 is the best on every query; lower is better.</p>"
            + "".join(f'<p class="caption">{esc(n)}</p>' for n in notes))
    return slide("Results", body, where(m, mm))


def findings_slide(prose):
    items = "".join(f"<li>{inline(t)}</li>" for t in prose["key_findings"])
    return slide("Key findings", f'<ul class="points n{len(prose["key_findings"])}">{items}</ul>')


def systems_slide(m, prose):
    names = []
    for directory in m["order"]:
        version = (prose or {}).get("versions", {}).get(directory, {}).get("version")
        system = next((s for mm in m["machines"] for s in mm["systems"] if s["directory"] == directory), None)
        names.append((m["names"][directory], version, system))
    if len(names) <= 8:
        rows = [[f"<b>{esc(name)}</b>", esc(version or "–"),
                 esc(", ".join(s["tags"][:3])) if s else '<span class="muted">no result</span>',
                 ("proprietary" if s["proprietary"] else "open source") if s else "–"] for name, version, s in names]
        listing = table(["System", "Version", "Kind", "License"], rows, cls=f"rows{len(rows)}")
    else:
        listing = '<ul class="names">' + "".join(
            f"<li><b>{esc(name)}</b>" + (f' <span class="muted">{esc(version)}</span>' if version else "") + "</li>"
            for name, version, _ in names) + "</ul>"
    machines = "; ".join(f"{mm['machine']}" + (f" ({mm['description']})" if mm["description"] else "") for mm in m["machines"])
    body = (listing + f'<p class="caption">Each system alone on a new machine: {esc(machines)}. Installed, started and '
            "loaded by its own scripts from the ClickBench repository.</p>")
    return slide("What was compared", body)


def method_slide(m):
    g = m["generation"]
    made = f"{g.get('generated')} candidates, {g.get('valid')} valid. " if g.get("generated") else ""
    steps = [
        ("Queries", f"{len(m['queries'])} queries written by a language model for this group. {made}"
                    "Nobody knows them before the run."),
        ("Translation", "Portable SQL, translated by the model into the dialect of every system."),
        ("Data", f"{data.rows_in_words(m['rows']) if m['rows'] else 'The'} rows: the ClickBench table, obfuscated with "
                 "a random seed. Every machine generates the same data."),
        ("Run", f"Every query {m['repeats']} times, {m['parallel']} at once, in the same pseudorandom order on every "
                f"system. {m['query_timeout']} s per query."),
        ("Validation", "Every output is compared with reference results that ClickHouse computes on the same data."),
    ]
    cells = "".join(f'<li><span class="step">{i}</span><h3>{title}</h3><p>{esc(text)}</p></li>'
                    for i, (title, text) in enumerate(steps, 1))
    body = (f'<ol class="method">{cells}</ol>'
            '<p class="caption"><b>Relative time</b> of a system: the geometric mean over the queries of '
            "(0.01 + t) / (0.01 + t<sub>best</sub>), where t is the average time of its runs. A failed run (wrong "
            "result, error, timeout, unsupported) counts as 5 times the slowest correct run of the query.</p>")
    return slide("Method", body)


def workload_slide(m):
    counts = m["feature_counts"]
    rows = [{"label": data.FEATURES.get(f, f), "value": n, "text": str(n)}
            for f, n in sorted(counts.items(), key=lambda kv: -kv[1])]
    if not rows:
        return ""
    body = (f'<div class="fit">{big_bars(rows, "The number of queries that use a feature")}</div>'
            f'<p class="caption">The number of the {len(m["queries"])} queries that use a SQL feature; a query uses '
            "several. The set is sampled to cover the features evenly.</p>")
    return slide("The queries", body)


def ranking_slide(m, mm):
    n = len(mm["systems"]) + len(mm["missing"])
    few = n <= 5
    row = max(18, min(46, (200 if few else 420) / max(n, 1)))
    svg = charts.ranking(mm, width=WIDTH, size=max(11, min(22, row * 0.6)), row_height=row)
    body = f'<div class="fit">{svg}</div>'
    if few:
        rows = []
        for s in mm["systems"]:
            within = s["within"][2]
            rows.append([esc(s["name"]), ("no correct result" if s["dead"] else f"<b>{data.ratio(s['geomean'])}</b>", "n"),
                         (f"{s['counts']['ok']} of {s['executions']}", "n"), (str(s["wins"]), "n"),
                         ("–" if within is None else f"{within:.0%}", "n"), (data.seconds(s["total_time"]), "n")])
        body += table(["System", ("Relative time", "n"), ("Correct runs", "n"), ("Fastest on, queries", "n"),
                       ("Within 2× of the best", "n"), ("Total time, s", "n")], rows, cls="compact")
    else:
        body += ('<p class="caption">Relative time (the geometric mean of the time relative to the best system on '
                 "every query). Lower is better.</p>")
    return slide("Ranking", body, where(m, mm))


def profile_slide(m, mm):
    svg = charts.profile(mm, width=WIDTH, size=18, height=330)
    if not svg:
        return ""
    body = (f'<div class="fill">{chart(svg)}</div>'
            '<p class="caption">The share of the queries that a system answers correctly within a factor of the best '
            "time on the query. A curve that rises early is close to the best on most queries; a curve that ends "
            "below 100% has queries without a correct result.</p>")
    return slide("How far apart the systems are", body, where(m, mm))


def correctness_slide(m, mm):
    rows = []
    for s in mm["systems"]:
        c = s["counts"]
        rows.append([esc(s["name"]), (charts.segments(c, s["executions"]), "segcell"), (page.num(c["ok"]), "n"),
                     (page.num(c["wrong"]), "n"), (page.num(c["error"]), "n"), (page.num(c["timeout"]), "n"),
                     (page.num(c["unsupported"]), "n"), (page.num(s["restarts"]), "n")])
    for x in mm["missing"]:
        rows.append([esc(x["name"]), ('<span class="muted">no result</span>', "")] + [("–", "n")] * 6)
    body = (table(["System", "Runs", ("Correct", "n"), ("Wrong", "n"), ("Error", "n"), ("Timeout", "n"),
                   ("Unsupported", "n"), ("Restarts", "n")], rows, cls=f"rows{min(len(rows), 18)}")
            + charts.status_legend(["ok", "wrong", "error", "timeout", "unsupported", "unverified"]))
    return slide("Correctness and stability", body, where(m, mm))


def load_slide(m, mm):
    systems = [s for s in mm["systems"] if s["load_time"] is not None or isinstance(s["data_size"], (int, float))]
    if not systems:
        return ""
    load = [{"label": s["name"], "value": s["load_time"], "text": data.seconds(s["load_time"])} for s in systems]
    size = [{"label": s["name"], "value": s["data_size"] if isinstance(s["data_size"], (int, float)) else None,
             "text": data.size(s["data_size"])} for s in systems]
    body = ('<div class="pair">'
            f'<div><h3>Load time, s</h3><div class="fit">{big_bars(load, "Load time in seconds", width=540, room=360)}</div></div>'
            f'<div><h3>Data size</h3><div class="fit">{big_bars(size, "Data size", width=540, room=360)}</div></div>'
            "</div>"
            '<p class="caption">The time of the load of the system, by its own load script, and the size of its data '
            "after the load.</p>")
    return slide("Load and storage", body, where(m, mm))


def heatmap_slide(m, mm):
    body = (f'<div class="fill heat">{chart(charts.heatmap(mm, m["queries"], link=False))}</div>'
            + charts.heatmap_legend())
    systems = [s for s in mm["systems"] if not s["dead"]]
    if len(mm["systems"]) <= 6 and systems:
        share = lambda x: "–" if x is None else f"{x:.0%}"  # noqa: E731
        rows = [[esc(s["name"]), (str(s["wins"]), "n")] + [(share(s["within"][f]), "n") for f in (1.5, 2, 5, 10)]
                for s in systems]
        body += table(["The share of the queries answered correctly within", ("Fastest on, queries", "n"), ("1.5×", "n"),
                       ("2×", "n"), ("5×", "n"), ("10× of the best", "n")], rows, cls="compact")
    else:
        body += ('<p class="caption">Every query (a column) on every system (a row): the time relative to the best '
                 "system on the query. Darker is slower.</p>")
    return slide("Every query on every system", body, where(m, mm))


def mini_bars(mm, qid):
    """The times of the systems on a query, as small bars."""
    brief = data.brief_names(s["name"] for s in mm["systems"] + mm["missing"])
    top = max((s["cells"][qid]["average"] or 0 for s in mm["systems"]), default=0)
    out = []
    for s in mm["systems"][:6]:
        cell = s["cells"][qid]
        if cell["outcome"] == "none":
            continue
        if cell["average"] is None:
            value, width = "failed", 0
        else:
            value, width = f"{data.seconds(cell['average'])} s", (100 * cell["average"] / top if top else 0)
        out.append(f'<div class="mini"><span class="who">{esc(charts.shorten(brief[s["name"]], 18))}</span>'
                   f'<span class="track"><i style="width:{width:.1f}%"></i></span><span class="val">{value}</span></div>')
    return "".join(out)


def notable_slides(m, prose):
    ids = {q["id"] for q in m["queries"]}
    mm = m["machines"][0]
    items = [q for q in prose["notable_queries"] if q["id"] in ids]
    # A query takes a row of bars per system (mini_bars shows up to six):
    # three queries fit a slide with up to three systems, two with more.
    bars = max((sum(1 for s in mm["systems"][:6] if s["cells"][q["id"]]["outcome"] != "none") for q in items), default=0)
    per = 3 if bars <= 3 else 2
    items = items[:3 * per]
    out = []
    for start in range(0, len(items), per):
        part = items[start:start + per]
        body = "".join(
            f'<div class="notable"><div class="what"><h3><span class="qid">{esc(q["id"])}</span>{inline(q["title"])}</h3>'
            f'{mini_bars(mm, q["id"])}</div><p>{inline(q["comment"])}</p></div>' for q in part)
        out.append(slide("Notable queries", f'<div class="notables n{len(part)}">{body}</div>',
                         where(m, mm) or (f"{start // per + 1} of {(len(items) + per - 1) // per}" if len(items) > per else "")))
    return out


def failures_slide(m, mm):
    rows = []
    for s in mm["systems"]:
        if not s["failures"]:
            continue
        if not s["failure_kinds"]:
            continue
        kind = s["failure_kinds"][0]
        rows.append([esc(s["name"]), (page.num(s["failures"]), "n"),
                     f'<span class="st st-{kind["status"]}"></span>{page.STATUS_WORDS[kind["status"]]}, {page.num(kind["runs"])} runs: '
                     f'<span class="message">{esc(page.one_line(kind["detail"], 110)) or "no message"}</span>'])
    for x in mm["missing"]:
        rows.append([esc(x["name"]), ("–", "n"),
                     "its machine has not reported" if x["pending"] else
                     f'no result: <span class="message">{esc(page.one_line(x["error"], 130))}</span>'])
    if not rows:
        return ""
    more = f" The report has the other {len(rows) - 9} systems with failures." if len(rows) > 9 else ""
    rows = rows[:9]
    body = (table(["System", ("Failed runs", "n"), "The most frequent failure"], rows, cls=f"failures rows{len(rows)}")
            + f'<p class="caption">A failure is a result: a system is not run again with other settings.{more}</p>')
    return slide("Failures", body, where(m, mm))


def requirements_slide(m, mm):
    # Without a level for anyone there is nothing to show: the report has the reasons.
    if not any(v.get("level") for v in mm["production"]):
        return ""
    rows = []
    more = (f" The report has the other {len(mm['production']) - 14} systems." if len(mm["production"]) > 14 else "")
    for v in mm["production"][:14]:
        gap = lambda x: "–" if x is None else data.ratio(x)  # noqa: E731
        rows.append([esc(m["names"].get(v["directory"], v["directory"])), esc(v.get("category") or "–"),
                     (page.num(v.get("restarts")), "n"), (page.num(v.get("timeouts")), "n"),
                     (gap(v.get("widening")), "n"),
                     (f"<b>{esc(v['level'])}</b>"
                      # The columns of a system without a result are empty: the level needs its reason.
                      + (' <span class="muted">· no result</span>' if v.get("restarts") is None else ""))
                     if v.get("level") else '<span class="muted">not assessed</span>'])
    body = (table(["System", "Category in ClickBench", ("Restarts", "n"), ("Timeouts", "n"), ("Widening of the gap", "n"),
                   "Requirements passed"], rows, cls=f"rows{len(rows)}")
            + '<p class="caption">The Production category of ClickBench requires that changed queries do not lead to '
            "crashes or deadlocks and do not widen the gap to ClickHouse by more than two times; Challenger allows ten "
            "times. The widening is the gap on these random queries over the gap on the 43 standard queries. "
            f"{esc(data.baseline_note(mm['production'], m['names']))}{more}</p>")
    return slide("Category requirements", body, where(m, mm))


def caveats_slide(m, prose):
    # The last two are of every whitepaper, whatever the commentary says, and the proof-reading leaves them alone.
    fixed = ["One run of one set of random queries: another group has other queries and other figures.",
             "ClickBench is developed by ClickHouse, which is one of the compared systems and computes the reference "
             "results. The method, the code, the queries, the results and the logs are public."]
    items = [f"<li>{inline(t)}</li>" for t in (prose["caveats"] if prose else [])[:6 - len(fixed)]]
    items += [f'<li class="fixed">{inline(t)}</li>' for t in fixed]
    return slide("Limitations", f'<ul class="points n{len(items)}">{"".join(items)}</ul>')


def reproduce_slide(m):
    first = m["machines"][0]
    example = (first["systems"] or first["missing"])[0]
    command = (f"git clone {data.REPOSITORY}.git && cd ClickBench\n"
               f"RESULTS={m['results_path']}\n"
               f"python3 random/lib/payload.py restore $RESULTS {example['directory']} ~/payload\n"
               f"git checkout {(example.get('commit') or m['commit'] or 'main')[:12]}\n"
               f"export RANDOM_SEED={m['seed']} RANDOM_ROWS={m['rows']} \\\n"
               f"       RANDOM_CLICKHOUSE_VERSION={m['clickhouse_version']}\n"
               f"sudo -E random/lib/run-system.sh {example['directory']} ~/payload /random-work")
    body = (f'<pre class="code"><code>{esc(command)}</code></pre>'
            '<ul class="links">'
            f'<li><b>The benchmark</b><span><a href="{data.REPOSITORY}">{esc(data.REPOSITORY.replace("https://", ""))}</a>, '
            "the directory <code>random</code></span></li>"
            f'<li><b>The results of this group</b><span><code>{esc(m["results_path"])}</code><br>every query, '
            "translation and run</span></li>"
            "<li><b>The report</b><span>The whitepaper of this group has every query with its SQL and times, the links "
            "to the logs of the machines and the full instructions.</span></li></ul>")
    return slide("Reproduce it", body)


SCRIPT = """
(function () {
  var deck = document.getElementById('deck');
  var slides = [].slice.call(deck.querySelectorAll('.slide'));
  var bar = document.getElementById('progress');
  var current = 0;
  function fit() {
    var s = Math.min(window.innerWidth / 1280, window.innerHeight / 720);
    deck.style.transform = 'translate(-50%, -50%) scale(' + s + ')';
  }
  function show(n) {
    current = Math.max(0, Math.min(slides.length - 1, n));
    slides.forEach(function (s, i) { s.classList.toggle('current', i === current); });
    bar.style.width = (100 * (current + 1) / slides.length) + '%';
  }
  document.addEventListener('keydown', function (e) {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    var k = e.key;
    if (k === 'ArrowRight' || k === 'ArrowDown' || k === 'PageDown' || k === ' ' || k === 'Enter') show(current + 1);
    else if (k === 'ArrowLeft' || k === 'ArrowUp' || k === 'PageUp' || k === 'Backspace') show(current - 1);
    else if (k === 'Home') show(0);
    else if (k === 'End') show(slides.length - 1);
    else if (k === 'f' || k === 'F') { if (document.fullscreenElement) document.exitFullscreen(); else if (document.documentElement.requestFullscreen) document.documentElement.requestFullscreen(); return; }
    else return;
    e.preventDefault();
  });
  document.addEventListener('click', function (e) {
    if (e.target.closest && e.target.closest('a')) return;
    if (window.getSelection && String(window.getSelection())) return;
    show(current + (e.clientX < window.innerWidth / 3 ? -1 : 1));
  });
  var startX = null;
  document.addEventListener('touchstart', function (e) { startX = e.touches[0].clientX; }, { passive: true });
  document.addEventListener('touchend', function (e) {
    if (startX === null) return;
    var dx = e.changedTouches[0].clientX - startX;
    startX = null;
    if (Math.abs(dx) > 40) { show(current + (dx < 0 ? 1 : -1)); e.preventDefault(); }
  });
  window.addEventListener('resize', fit);
  document.documentElement.classList.add('js');
  fit();
  show(0);
})();
"""


def render(m, prose, logs, generated):
    slides = [title_slide(m, prose, generated)]
    for mm in m["machines"]:
        slides.append(results_slide(m, mm))
    if prose and prose.get("key_findings"):
        slides.append(findings_slide(prose))
    slides += [systems_slide(m, prose), method_slide(m), workload_slide(m)]
    for mm in m["machines"]:
        slides += [ranking_slide(m, mm), profile_slide(m, mm), correctness_slide(m, mm), load_slide(m, mm),
                   heatmap_slide(m, mm)]
    if prose and prose.get("notable_queries"):
        slides += notable_slides(m, prose)
    for mm in m["machines"]:
        slides += [failures_slide(m, mm), requirements_slide(m, mm)]
    slides += [caveats_slide(m, prose), reproduce_slide(m)]
    slides = [s for s in slides if s]
    running = f"Randomized ClickBench · group {m['group'][:8]} · {m['date']}"
    numbered = []
    for i, s in enumerate(slides, 1):
        footer = f'<footer><span>{esc(running)}</span><span>{i} / {len(slides)}</span></footer>'
        numbered.append(s[:-len("</section>")] + footer + "</section>")
    title = page.title(m)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)} – Randomized ClickBench presentation</title>
<meta name="description" content="{esc(running)}">
<link id="icon" rel="icon" href="data:,">
<style>
{page.fonts_css()}
{page.read("slides.css")}
</style>
</head>
<body>
<div id="deck">
{''.join(numbered)}
</div>
<div id="progress"></div>
<script>{SCRIPT}</script>
</body>
</html>
"""
