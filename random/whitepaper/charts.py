"""The charts of the whitepaper, as inline SVG: static, no scripts, the same
in the HTML report, the PDF and the presentation.

  bars(rows, ...)              ranked horizontal bars of one measure
  dots(rows, ...)              the same on a logarithmic axis, for a wide spread
  ranking(machine)             bars() or dots() of the geomeans, by their spread
  segments(counts, total)      a thin bar of the outcomes of the runs
  profile(machine)             the share of the queries within a factor of the best
  heatmap(machine, queries)    queries x systems, colored by the ratio to the best

One measure is one color; the colors of the series of profile() are a
categorical palette checked for color vision deficiencies, the heatmap is one
hue from light to dark, and red and orange mean failures only. Every chart
has its values in a table next to it, and every mark has a <title> with its
value (a tooltip in a browser).
"""

import html
import math

FONT = "Paper Sans, Source Sans 3, Arial, sans-serif"
INK = "#0b0c0c"
MUTED = "#505a5f"
GRID = "#e4e4e4"
AXIS = "#b1b4b6"
BLUE = "#257de0"
CONTEXT = "#c2c2c2"
# Categorical, in this order (adjacent pairs stay apart under protanopia and deuteranopia).
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17"]
# One hue, light to dark: the ratio to the best time.
RAMP = [(1.1, "#cce3fd", "within 1.1×"), (2, "#84b9f3", "1.1–2×"), (5, "#519ced", "2–5×"),
        (10, "#2370cd", "5–10×"), (math.inf, "#0f4a96", "over 10×")]
STATUS = {"ok": "#0b0c0c", "wrong": "#dc3c3d", "error": "#f18a59", "timeout": "#fbb315",
          "unsupported": "#b1b4b6", "unverified": "#84b9f3"}
STATUS_TITLES = {"ok": "Correct", "wrong": "Wrong result", "error": "Error", "timeout": "Timeout",
                 "unsupported": "Unsupported", "unverified": "Unverified"}
FAILED_ALL = "#dc3c3d"
FAILED_SOME = "#f18a59"
UNUSABLE = "#e4e4e4"

# The width of the text of the font, in em, on average (digits are 0.5).
EM = 0.5


def esc(s):
    return html.escape(str(s), quote=True)


def width_of(text, size):
    return len(str(text)) * size * EM


def shorten(text, limit):
    text = str(text)
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def svg(width, height, body, label):
    return (f'<svg class="chart" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width:g} {height:g}" '
            f'width="{width:g}" height="{height:g}" role="img" aria-label="{esc(label)}" '
            f'font-family="{FONT}" font-size="13" fill="{INK}">{"".join(body)}</svg>')


def text(x, y, s, anchor="start", size=13, weight=None, fill=None):
    attrs = f'x="{x:.1f}" y="{y:.1f}" dy="0.35em" text-anchor="{anchor}" font-size="{size:g}"'
    if weight:
        attrs += f' font-weight="{weight}"'
    if fill:
        attrs += f' fill="{fill}"'
    return f"<text {attrs}>{esc(s)}</text>"


def rect(x, y, w, h, fill, title=None):
    inner = f"<title>{esc(title)}</title>" if title else ""
    return f'<rect x="{x:.2f}" y="{y:.2f}" width="{max(w, 0):.2f}" height="{h:.2f}" fill="{fill}">{inner}</rect>'


def line(x1, y1, x2, y2, stroke=GRID, width=1, dash=None):
    extra = f' stroke-dasharray="{dash}"' if dash else ""
    return (f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{stroke}" '
            f'stroke-width="{width:g}"{extra}/>')


def label_column(rows, size, limit=34):
    widest = max((width_of(shorten(r["label"], limit), size) for r in rows), default=0)
    return min(widest * 1.06 + size, 23 * size)


def bars(rows, label, width=760, unit="", size=13, row_height=30, thickness=18, color=BLUE):
    """rows: [{"label", "value" (None: no bar), "text" (the value as printed), "note" (instead of a value)}]."""
    left = label_column(rows, size)
    values = [r["value"] for r in rows if r.get("value") is not None]
    top = max(values, default=1) or 1
    right = max((width_of(r.get("text") or r.get("note") or "", size) for r in rows), default=0) + 14
    plot = width - left - right
    body = []
    height = len(rows) * row_height + 6
    body.append(line(left, 0, left, height - 4, AXIS))
    for i, r in enumerate(rows):
        y = 3 + i * row_height + row_height / 2
        body.append(text(left - 10, y, shorten(r["label"], 34), "end", size, weight=r.get("weight")))
        if r.get("value") is None:
            body.append(text(left + 8, y, r.get("note") or "–", size=size, fill=MUTED))
            continue
        w = max(plot * r["value"] / top, 1.5)
        body.append(rect(left, y - thickness / 2, w, thickness, r.get("color") or color,
                         f"{r['label']}: {r['text']}{unit}"))
        body.append(text(left + w + 7, y, r["text"], size=size, weight=600))
    return svg(width, height, body, label)


def log_ticks(top):
    ticks, decade = [], 1
    while decade <= top * 1.0001:
        for m in (1, 2, 5):
            if decade * m <= top * 1.0001:
                ticks.append(decade * m)
        decade *= 10
    return ticks


def dots(rows, label, width=760, size=13, row_height=28):
    """The values of bars() as dots on a logarithmic axis that starts at 1:
    for ratios that span orders of magnitude, where bars from zero would
    leave the small ones invisible."""
    left = label_column(rows, size)
    values = [r["value"] for r in rows if r.get("value") is not None]
    top = max(max(values, default=1), 2)
    upper = next((t for t in (2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000) if t >= top),
                 10 ** math.ceil(math.log10(top)))
    right = 5 * size
    plot = width - left - right
    head = 1.7 * size

    def x(v):
        return left + plot * math.log(max(v, 1)) / math.log(upper)

    body = []
    height = head + len(rows) * row_height + 4
    for t in log_ticks(upper):
        body.append(line(x(t), head, x(t), height - 4, AXIS if t == 1 else GRID))
        body.append(text(x(t), 0.7 * size, f"{t:g}×", "middle", size * 0.88, fill=MUTED))
    for i, r in enumerate(rows):
        y = head + i * row_height + row_height / 2
        body.append(text(left - 10, y, shorten(r["label"], 34), "end", size, weight=r.get("weight")))
        if r.get("value") is None:
            body.append(text(left + 8, y, r.get("note") or "–", size=size, fill=MUTED))
            continue
        cx = x(r["value"])
        body.append(line(left, y, cx, y, CONTEXT, 1))
        body.append(f'<circle cx="{cx:.1f}" cy="{y:.1f}" r="{size * 0.4:.1f}" fill="{BLUE}" stroke="#fff" stroke-width="2">'
                    f'<title>{esc(r["label"])}: {esc(r["text"])}</title></circle>')
        body.append(text(cx + size * 0.85, y, r["text"], size=size, weight=600))
    return svg(width, height, body, label)


def ranking(machine, width=760, size=13, row_height=None):
    """The geomean of the relative times of every system of a machine type."""
    rows = []
    for s in machine["systems"]:
        if s["dead"] or s["geomean"] is None:
            rows.append({"label": s["name"], "value": None, "note": "no correct result"})
        else:
            rows.append({"label": s["name"], "value": s["geomean"], "text": f"{s['geomean']:.2f}"})
    for m in machine["missing"]:
        rows.append({"label": m["name"], "value": None, "note": "no result"})
    values = [r["value"] for r in rows if r["value"] is not None]
    label = f"Relative time (geomean) on {machine['machine']}, lower is better"
    if values and max(values) / min(values) > 12:
        return dots(rows, label, width, size, row_height or 28)
    return bars(rows, label, width, size=size, row_height=row_height or 30, thickness=(row_height or 30) * 0.6)


def segments(counts, total, width=220, height=10):
    """The outcomes of the runs of a system as one thin bar."""
    body, x, gap = [], 0.0, 2
    shown = [(status, counts.get(status, 0)) for status in STATUS if counts.get(status, 0)]
    if not shown or not total:
        return ""
    usable = width - gap * (len(shown) - 1)
    for status, n in shown:
        w = max(usable * n / total, 1.5)
        body.append(rect(x, 0, w, height, STATUS[status], f"{STATUS_TITLES[status]}: {n} of {total}"))
        x += w + gap
    label = ", ".join(f"{STATUS_TITLES[status].lower()} {n}" for status, n in shown)
    return (f'<svg class="segments" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
            f'width="{width}" height="{height}" preserveAspectRatio="none" role="img" aria-label="{esc(label)}">'
            f'{"".join(body)}</svg>')


def steps(ratios, total, x, y, upper):
    """The path of the share of the queries within a factor: a step function."""
    points = [(x(1), y(0))]
    done = 0
    for r in ratios:
        if r > upper:
            break
        points.append((x(r), y(done / total)))
        done += 1
        points.append((x(r), y(done / total)))
    points.append((x(upper), y(done / total)))
    return "M" + " L".join(f"{px:.1f} {py:.1f}" for px, py in points), done / total


def spread(positions, spacing, limit):
    """Sorted positions moved apart to at least `spacing`, none past `limit`."""
    out = []
    for p in positions:
        out.append(max(p, out[-1] + spacing) if out else p)
    if out and out[-1] > limit:
        out[-1] = limit
        for k in range(len(out) - 2, -1, -1):
            out[k] = min(out[k], out[k + 1] - spacing)
    return out


def profile(machine, width=760, size=13, height=250):
    """For every system: the share of the queries answered correctly within a
    factor of the best time of the query, over the factor. height: of the
    plot, or of all the small charts together."""
    systems = [s for s in machine["systems"] if not s["dead"]]
    total = machine["usable"]
    if not systems or not total:
        return ""
    worst = max((s["profile"][-1] for s in systems if s["profile"]), default=2)
    upper = next(t for t in (2, 5, 10, 20, 50, 100, 1000, 10 ** 4, 10 ** 6) if t >= min(worst, 100))
    label = f"Share of the queries within a factor of the best time, on {machine['machine']}"
    if len(systems) <= len(SERIES):
        return profile_single(systems, total, upper, label, width, size, height)
    return profile_multiples(systems, total, upper, label, width, size, height)


def profile_axes(body, x, y, left, top, plot_w, plot_h, upper, size, x_title=True, y_labels=True):
    for share in (0, 0.25, 0.5, 0.75, 1):
        body.append(line(left, y(share), left + plot_w, y(share), AXIS if share == 0 else GRID))
        if y_labels:
            body.append(text(left - 8, y(share), f"{share:.0%}", "end", size * 0.88, fill=MUTED))
    for t in log_ticks(upper):
        body.append(line(x(t), top + plot_h, x(t), top + plot_h + 4, AXIS))
        body.append(text(x(t), top + plot_h + 1.1 * size, f"{t:g}×", "middle", size * 0.88, fill=MUTED))
    if x_title:
        body.append(text(left + plot_w / 2, top + plot_h + 2.6 * size, "Time relative to the best system on the query",
                         "middle", size * 0.92, fill=MUTED))


def profile_single(systems, total, upper, label, width, size, plot_h):
    left, top = 3.4 * size, 10
    names = [shorten(s["name"], 26) for s in systems]
    right = max(width_of(n, size) for n in names) * 1.12 + 6.3 * size
    plot_w = width - left - right

    def x(v):
        return left + plot_w * math.log(v) / math.log(upper)

    def y(share):
        return top + plot_h * (1 - share)

    body = []
    profile_axes(body, x, y, left, top, plot_w, plot_h, upper, size)
    ends = []
    for i, s in enumerate(systems):
        path, share = steps(s["profile"], total, x, y, upper)
        body.append(f'<path d="{path}" fill="none" stroke="{SERIES[i]}" stroke-width="2" stroke-linejoin="round">'
                    f'<title>{esc(s["name"])}: {share:.0%} of the queries within {upper:g}× of the best</title></path>')
        ends.append((y(share), i, share))
    # The names at the ends of the lines, pushed apart where they would
    # overlap, with a leader to the end of the line.
    ends.sort()
    labels = spread([e[0] for e in ends], size + 5, top + plot_h + 6)
    for (end_y, i, share), label_y in zip(ends, labels):
        ex = left + plot_w
        body.append(f'<circle cx="{ex:.1f}" cy="{end_y:.1f}" r="4" fill="{SERIES[i]}" stroke="#fff" stroke-width="2"/>')
        body.append(line(ex + 6, end_y, ex + 16, label_y, AXIS))
        body.append(rect(ex + 19, label_y - 0.38 * size, 0.76 * size, 0.76 * size, SERIES[i]))
        body.append(text(ex + 19 + 1.15 * size, label_y, f"{names[i]}  {share:.0%}", size=size))
    return svg(width, top + plot_h + 3.5 * size, body, label)


def profile_multiples(systems, total, upper, label, width, size, height):
    """One small chart per system, the others in gray: for more systems than colors."""
    columns = 3 if width < 700 else 4 if width < 1000 or len(systems) <= 8 else 5
    gap, left, top, axis_h = 1.4 * size, 3.1 * size, 1.7 * size, 1.7 * size
    cell_w = (width - left - gap * (columns - 1)) / columns
    rows = math.ceil(len(systems) / columns)
    # As tall as the height allows, and not taller than wide.
    plot_h = max(60, min(height * 1.8 / rows - top - axis_h - 10, cell_w * 0.6))
    cell_h = top + plot_h + axis_h + 10
    body = []
    for k, s in enumerate(systems):
        column, row = k % columns, k // columns
        ox = left + column * (cell_w + gap)
        oy = row * cell_h

        def x(v, ox=ox):
            return ox + cell_w * math.log(v) / math.log(upper)

        def y(share, oy=oy):
            return oy + top + plot_h * (1 - share)

        body.append(text(ox, oy + 0.6 * size, shorten(s["name"], int(cell_w / (size * EM))), size=size, weight=600))
        for share in (0, 0.5, 1):
            body.append(line(ox, y(share), ox + cell_w, y(share), AXIS if share == 0 else GRID))
            if column == 0:
                body.append(text(ox - 6, y(share), f"{share:.0%}", "end", size * 0.8, fill=MUTED))
        for t in (1, 10, 100):
            if t <= upper:
                body.append(text(x(t), oy + top + plot_h + 0.9 * size, f"{t:g}×",
                                 "start" if t == 1 else "end" if t == upper else "middle", size * 0.8, fill=MUTED))
        for other in systems:
            if other is not s:
                path, _ = steps(other["profile"], total, x, y, upper)
                body.append(f'<path d="{path}" fill="none" stroke="{CONTEXT}" stroke-width="1"/>')
        path, share = steps(s["profile"], total, x, y, upper)
        body.append(f'<path d="{path}" fill="none" stroke="{BLUE}" stroke-width="2" stroke-linejoin="round">'
                    f'<title>{esc(s["name"])}: {share:.0%} of the queries within {upper:g}× of the best</title></path>')
    return svg(width, rows * cell_h, body, label)


def ramp_color(r):
    return next(color for limit, color, _ in RAMP if r <= limit)


def heatmap(machine, queries, width=760, size=12, link=True):
    """Queries (columns) by systems (rows): the ratio of the system's time to
    the best one, darker is slower; red where every run failed, orange where
    some did."""
    systems = machine["systems"]
    if not systems or not queries:
        return ""
    left = label_column([{"label": s["name"]} for s in systems], size, 26)
    n = len(queries)
    cell_w = (width - left) / n
    cell_h = 16 if len(systems) <= 8 else 13
    top = 16
    body = []
    step = 10 if n > 40 else 5
    for k, q in enumerate(queries):
        if (k + 1) % step == 0 or k == 0:
            cx = left + k * cell_w + cell_w / 2
            fits = cx + width_of(q["id"], size - 2) / 2 + 2 <= width
            body.append(text(cx if fits else width, 6, q["id"], "middle" if fits else "end", size - 2, fill=MUTED))
    for i, s in enumerate(systems):
        y = top + i * (cell_h + 1)
        body.append(text(left - 8, y + cell_h / 2, shorten(s["name"], 26), "end", size))
        for k, q in enumerate(queries):
            cell = s["cells"][q["id"]]
            usable = machine["queries"][q["id"]]["usable"]
            if cell["outcome"] == "failed":
                fill, what = FAILED_ALL, "every run failed (" + ", ".join(sorted(set(cell["statuses"]))) + ")"
            elif cell["outcome"] == "partial":
                fill, what = FAILED_SOME, f"{cell['failed']} of {len(cell['runs'])} runs failed"
            elif cell["outcome"] == "none" or not usable or cell["ratio"] is None:
                fill, what = UNUSABLE, "no result"
            else:
                fill = ramp_color(cell["ratio"])
                what = f"{cell['average']:.3g} s, {cell['ratio']:.2f}× the best"
            mark = rect(left + k * cell_w, y, cell_w - 1, cell_h, fill, f"{q['id']}, {s['name']}: {what}")
            body.append(f'<a href="#{esc(q["id"])}">{mark}</a>' if link else mark)
    height = top + len(systems) * (cell_h + 1) + 2
    return svg(width, height, body, f"Every query on every system, on {machine['machine']}: the time relative to the best")


def heatmap_legend():
    """The key of heatmap(), as HTML."""
    items = [(color, title) for _, color, title in RAMP]
    items += [(FAILED_SOME, "some runs failed"), (FAILED_ALL, "every run failed"), (UNUSABLE, "no result")]
    return '<ul class="legend">' + "".join(
        f'<li><span class="swatch" style="background:{color}"></span>{esc(title)}</li>' for color, title in items) + "</ul>"


def status_legend(statuses):
    return '<ul class="legend">' + "".join(
        f'<li><span class="swatch" style="background:{STATUS[s]}"></span>{esc(STATUS_TITLES[s])}</li>'
        for s in statuses) + "</ul>"
