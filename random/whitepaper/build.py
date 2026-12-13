#!/usr/bin/env python3
"""Makes the whitepaper of a group of the randomized benchmark: the comparison
of its systems as a report (HTML and PDF) and as a presentation (HTML).

  build.py <random/results/YYYYMMDD/group.json> [--output dir]
      [--formats html,pdf,slides] [--commentary file | --no-commentary]
      [--logs-file file | --no-logs] [--sink URL] [--publish]
  build.py --pending [--days 7] [--built file] [--group id]
      Prints, as JSON, the groups that are finished and have no whitepaper yet
      (--built: a file with the names of the markers of the whitepapers that
      exist, see find-groups.sh), or the group with the given id, or with an
      id that starts so, whatever its state.

The group file is the one that collect-results.py stores. Three documents
are written, each one self-contained file:

  randomized-clickbench-<group>-whitepaper.html
  randomized-clickbench-<group>-whitepaper.pdf
  randomized-clickbench-<group>-presentation.html

and commentary.json, the commentary of the language model (prose.py), which
--commentary takes back to render the documents again without the model.
The numbers, the tables and the charts never come from the model (model.py).

The logs of the machines are read from the sink for the links to them and
for the versions of the systems (the install part of a log goes to the
model); --logs-file takes them from a file of JSON rows instead, --no-logs
does without. --publish posts the two HTML documents to pastila.nl and
prints the links (to the job summary, in a workflow).

The PDF needs WeasyPrint (pip install weasyprint); the commentary needs a
key of a model provider, see ../llm.py.
"""

import argparse
import datetime
import glob
import json
import os
import re
import sys
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
RANDOM_DIR = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(RANDOM_DIR))
import model as data  # noqa: E402
import page  # noqa: E402
import paper  # noqa: E402

GROUP_RE = re.compile(r"^[0-9a-f-]{36}$")
# A machine has a day for its run, and two hours more to shut down.
FINISHED_AFTER_HOURS = 28
RUN_LOG = "Randomized benchmark group: {group}, system: "
CLOUD_LOG = "Randomized benchmark cloud-init log: group {group}, system: "


def note(text):
    print(text, file=sys.stderr)


def fetch_logs(sink, group):
    """The logs that the machines of the group sent: [{system, machine, cloud, t, content}]."""
    assert GROUP_RE.match(group)
    run, cloud = RUN_LOG.format(group=group), CLOUD_LOG.format(group=group)
    query = f"""SELECT extract(content, 'system: ([a-z0-9_.-]+)') AS system,
               extract(content, 'Exit status: [0-9]+, instance type: ([a-z0-9.-]+),') AS machine,
               startsWith(content, '{cloud}') AS cloud, toString(time) AS t, content
        FROM sink.data
        WHERE time >= now() - INTERVAL 60 DAY
          AND (startsWith(content, '{run}') OR startsWith(content, '{cloud}'))
        ORDER BY time FORMAT JSONEachRow"""
    with urllib.request.urlopen(sink + "&query=" + urllib.parse.quote(query), timeout=300) as response:
        return [json.loads(line) for line in response.read().decode().splitlines() if line]


def log_links(rows, group):
    """{(system, machine): {"run": {url, time, exit, seconds}, "cloud": {url, time}}}:
    the latest log of every kind of every machine. A link reads the one row
    of the sink, by its time and its first line."""
    links = {}
    for row in rows:
        if not row.get("system") or not row.get("machine"):
            continue
        kind = "cloud" if int(row["cloud"]) else "run"
        first = (CLOUD_LOG if kind == "cloud" else RUN_LOG).format(group=group) + row["system"]
        query = (f"SELECT content FROM sink.data WHERE time = '{row['t']}' "
                 f"AND startsWith(content, '{first}\\n') LIMIT 1 FORMAT RawBLOB")
        entry = {"url": page.sink_url(query), "time": row["t"], "start": row["t"]}
        status = re.search(r"Exit status: (\d+), instance type: [a-z0-9.-]+, total time: (\d+)s", row["content"])
        if status:
            entry["exit"], entry["seconds"] = int(status.group(1)), int(status.group(2))
            # The attempt that was launched last counts, as in lib/attempts.py:
            # by the time its machine started, not by the time it reported.
            received = datetime.datetime.strptime(row["t"][:19], "%Y-%m-%d %H:%M:%S")
            entry["start"] = str(received - datetime.timedelta(seconds=entry["seconds"]))
        slot = links.setdefault((row["system"], row["machine"]), {})
        if kind not in slot or slot[kind]["start"] <= entry["start"]:
            slot[kind] = entry
    return links


def install_excerpts(rows):
    """{system: the install part of its run log}, of the attempt that counts."""
    import prose
    out = {}
    for (system, _), entry in sorted(links_of(rows).items()):
        excerpt = prose.install_excerpt(entry["content"])
        if excerpt:
            out.setdefault(system, excerpt)
    return out


def links_of(rows):
    """{(system, machine): the run log row of the attempt that was launched last}"""
    best = {}
    for row in rows:
        if int(row["cloud"]) or not row.get("system"):
            continue
        status = re.search(r"total time: (\d+)s", row["content"])
        received = datetime.datetime.strptime(row["t"][:19], "%Y-%m-%d %H:%M:%S")
        start = received - datetime.timedelta(seconds=int(status.group(1)) if status else 0)
        key = (row["system"], row.get("machine") or "")
        if key not in best or best[key][0] <= start:
            best[key] = (start, row)
    return {key: row for key, (_, row) in best.items()}


def write_pdf(html, path):
    import weasyprint
    weasyprint.HTML(string=html, base_url=HERE).write_pdf(path)


def entry(path, group):
    return {"group": group["group"], "short": group["group"][:8],
            "file": os.path.relpath(path, os.path.dirname(RANDOM_DIR)),
            "marker": f"random-whitepaper-{group['group']}-{data.fingerprint(group)}"}


def stored():
    """The stored groups that can have a whitepaper: (path, group)."""
    for path in sorted(glob.glob(os.path.join(RANDOM_DIR, "results", "*", "*.json"))):
        group = data.load(path)
        # The id becomes a part of the name of an artifact and of a URL.
        if GROUP_RE.match(str(group.get("group"))) and group.get("systems"):
            yield path, group


def pending(days, built):
    """The groups of the last days that are finished and not in `built`
    (the names of the markers of the whitepapers that exist)."""
    now = datetime.datetime.now(datetime.timezone.utc)
    out = []
    for path, group in stored():
        launched = group.get("launched") or (group.get("date") or "") + " 00:00:00"
        try:
            age = now - datetime.datetime.strptime(launched[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=datetime.timezone.utc)
        except ValueError:
            continue
        if age > datetime.timedelta(days=days):
            continue
        # Without a result and without a log: the machine may still run.
        waiting = [m for m in group.get("missing", []) if m.get("pending") or not m.get("machine")]
        if waiting and age < datetime.timedelta(hours=FINISHED_AFTER_HOURS):
            continue
        item = entry(path, group)
        if item["marker"] not in built:
            out.append(item)
    return out


def named(prefix):
    """The group with this id, or with an id that starts so."""
    if not re.match(r"^[0-9a-f-]{8,36}$", prefix):
        sys.exit("A group is named by its id or by the first characters of it, 8 or more")
    found = [entry(path, group) for path, group in stored() if group["group"].startswith(prefix)]
    if len(found) != 1:
        sys.exit(f"{len(found)} stored groups with a result have an id that starts with {prefix}")
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("group", nargs="?")
    parser.add_argument("--output", default="random-whitepaper")
    parser.add_argument("--formats", default="html,pdf,slides")
    parser.add_argument("--commentary")
    parser.add_argument("--no-commentary", action="store_true")
    parser.add_argument("--logs-file")
    parser.add_argument("--no-logs", action="store_true")
    parser.add_argument("--sink", default=page.SINK)
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--pending", action="store_true")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--built")
    parser.add_argument("--group", dest="named")
    args = parser.parse_args()

    if args.pending:
        built = set()
        if args.built:
            with open(args.built) as f:
                built = {line.strip() for line in f if line.strip()}
        print(json.dumps(named(args.named) if args.named else pending(args.days, built)))
        return
    if not args.group:
        parser.error("the group file is required")

    group = data.load(args.group)
    if not group.get("systems"):
        sys.exit("No system of the group has a result: there is nothing to compare")
    m = data.build(group)
    formats = set(args.formats.split(","))
    os.makedirs(args.output, exist_ok=True)

    rows = []
    if args.logs_file:
        with open(args.logs_file) as f:
            rows = [json.loads(line) for line in f if line.strip()]
    elif not args.no_logs:
        rows = fetch_logs(args.sink, m["group"])
    logs = log_links(rows, m["group"])
    note(f"whitepaper: group {m['group']}, {len(m['order'])} systems, {len(rows)} logs")

    commentary = None
    if args.commentary:
        with open(args.commentary) as f:
            commentary = json.load(f)
    elif not args.no_commentary:
        import prose
        commentary = prose.write(m, install_excerpts(rows))
    if commentary is not None:
        with open(os.path.join(args.output, "commentary.json"), "w") as f:
            json.dump(commentary, f, indent=1, ensure_ascii=False)

    generated = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    name = f"randomized-clickbench-{m['group'][:8]}"
    written = {}
    if formats & {"html", "pdf"}:
        report = paper.render(m, commentary, logs, generated)
        if "html" in formats:
            written["report"] = os.path.join(args.output, name + "-whitepaper.html")
            with open(written["report"], "w", encoding="utf-8") as f:
                f.write(report)
        if "pdf" in formats:
            written["pdf"] = os.path.join(args.output, name + "-whitepaper.pdf")
            write_pdf(report, written["pdf"])
    if "slides" in formats:
        import slides
        written["slides"] = os.path.join(args.output, name + "-presentation.html")
        with open(written["slides"], "w", encoding="utf-8") as f:
            f.write(slides.render(m, commentary, logs, generated))
    for path in written.values():
        note(f"whitepaper: wrote {path} ({os.path.getsize(path):,} bytes)")

    summary = [f"### Whitepaper of the group `{m['group']}`", "", f"{page.title(m)}, launched on {m['date']}.", ""]
    if args.publish:
        import pastila
        for key, title in (("report", "The report"), ("slides", "The presentation")):
            if key in written:
                with open(written[key], encoding="utf-8") as f:
                    url = pastila.post(f.read(), extension=".html", compress=True)
                summary.append(f"- {title}: {url}")
    summary.append("- The report as HTML and as PDF and the presentation are the artifacts of this run.")
    text = "\n".join(summary) + "\n"
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(text)


if __name__ == "__main__":
    main()
