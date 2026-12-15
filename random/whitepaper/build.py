#!/usr/bin/env python3
"""Makes the whitepaper of a group of the randomized benchmark: the comparison
of its systems as a report (HTML and PDF) and as a presentation (HTML).

  build.py <random/results/YYYYMMDD/group.json> [--output dir]
      [--formats html,pdf,slides | commentary] [--commentary file | --no-commentary]
      [--proofreading file | --no-proofreading]
      [--logs-file file | --no-logs] [--sink URL] [--publish]
  build.py --pending [--days 7] [--group id]
      Prints, as JSON, the groups of the last days that are finished (which
      of them have a whitepaper already, find-groups.sh knows), or the group
      with the given id, or with an id that starts so, whatever its state.

The group file is the one that collect-results.py stores. Three documents
are written, each one self-contained file:

  randomized-clickbench-<group>-whitepaper.html
  randomized-clickbench-<group>-whitepaper.pdf
  randomized-clickbench-<group>-presentation.html

and commentary.json, the commentary of the language model (prose.py), which
--commentary takes back to render the documents again without the model.
The numbers, the tables and the charts never come from the model (model.py).

After the commentary, the model proofreads the documents as they are
rendered (proofread.py): it can give them a better title and correct their
paragraphs and list items, within checks that keep the facts as they are.
The corrections are written to proofreading.json, which --proofreading takes
back; --no-proofreading leaves the pass out. The documents of --commentary
without --proofreading are not proofread: that needs the model.

The logs of the machines are read from the sink for the links to them and
for the versions of the systems (the install part of a log goes to the
model); --logs-file takes them from a file of JSON rows instead, --no-logs
does without. --publish posts the two HTML documents to pastila.nl and
prints the links (to the job summary, in a workflow).

The group file and the logs come from a table that anyone can insert into,
and the documents are published. So the file is checked (check.py), the
commentary is checked against the data (prose.py), also the one of
--commentary, the corrections of the proof-reading are checked against the
text they correct (proofread.py), also the ones of --proofreading, and what
renders the documents needs no key: the workflow asks the model in one step
(--formats commentary: commentary.json, proofreading.json and logs.jsonl
are written and nothing else) and renders in the next one (--commentary,
--proofreading, --logs-file), which has no secrets.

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
import check  # noqa: E402
import model as data  # noqa: E402
import page  # noqa: E402
import paper  # noqa: E402

# A machine has a day for its run, and two hours more to shut down.
FINISHED_AFTER_HOURS = 28
RUN_LOG = "Randomized benchmark group: {group}, system: "
CLOUD_LOG = "Randomized benchmark cloud-init log: group {group}, system: "
# The last line of a run log. The numbers are bounded: a log is not trusted.
LOG_STATUS = re.compile(r"Exit status: (\d{1,3}), instance type: [a-z0-9.-]{1,31}, total time: (\d{1,7})s")
LOG_TIME = re.compile(check.DATE + r" [0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,9})?")


def note(text):
    print(text, file=sys.stderr)


def warn(text, file=None):
    """A note that a run of a workflow shows on its page as well."""
    note(text)
    if os.environ.get("GITHUB_ACTIONS"):
        # One line; "%" starts an escape in a workflow command.
        line = " ".join(text.split()).replace("%", "%25")
        print(f"::warning{f' file={file}' if file else ''}::{line}", file=sys.stderr)


def fetch_logs(sink, group):
    """The logs that the machines of the group sent: [{system, machine, cloud, t, content}]."""
    if not re.fullmatch(check.GROUP, group):
        raise ValueError("not the id of a group")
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


def attempts(rows):
    """The rows of the logs, each checked, with what its last line says:
    [{kind, system, machine, t, start, exit, seconds, content}]. start is the
    time the machine started, by which the attempts of a system are ordered,
    as in lib/attempts.py: the attempt that was launched last counts, not the
    one that reported last. A row that is not of the known form is left out:
    the rows come from the sink, or from a file."""
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        system, machine, t, content = row.get("system"), row.get("machine"), row.get("t"), row.get("content")
        if not (isinstance(system, str) and re.fullmatch(check.DIRECTORY, system)
                and isinstance(t, str) and LOG_TIME.fullmatch(t) and isinstance(content, str)):
            continue
        if not (isinstance(machine, str) and re.fullmatch(check.MACHINE, machine)):
            machine = ""
        try:
            received = datetime.datetime.strptime(t[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        entry = {"kind": "cloud" if str(row.get("cloud")) == "1" else "run", "system": system, "machine": machine,
                 "t": t, "start": received, "exit": None, "seconds": None, "content": content}
        status = LOG_STATUS.search(content)
        if status:
            entry["exit"], entry["seconds"] = int(status.group(1)), int(status.group(2))
            try:
                entry["start"] = received - datetime.timedelta(seconds=entry["seconds"])
            except OverflowError:
                continue
        out.append(entry)
    return out


def latest_logs(rows):
    """{(system, machine, kind): the log of the attempt that was launched last}"""
    best = {}
    for entry in attempts(rows):
        key = (entry["system"], entry["machine"], entry["kind"])
        if key not in best or best[key]["start"] <= entry["start"]:
            best[key] = entry
    return best


def log_links(rows, group):
    """{(system, machine): {"run": {url, time, exit, seconds}, "cloud": {url, time}}}:
    the latest log of every kind of every machine. A link reads the one row
    of the sink, by its time and its first line."""
    links = {}
    for (system, machine, kind), entry in latest_logs(rows).items():
        if not machine:
            continue
        first = (CLOUD_LOG if kind == "cloud" else RUN_LOG).format(group=group) + system
        query = (f"SELECT content FROM sink.data WHERE time = '{entry['t']}' "
                 f"AND startsWith(content, '{first}\\n') LIMIT 1 FORMAT RawBLOB")
        links.setdefault((system, machine), {})[kind] = {
            "url": page.sink_url(query), "time": entry["t"], "exit": entry["exit"], "seconds": entry["seconds"]}
    return links


def install_excerpts(rows):
    """{system: the install part of its run log}, of the attempt that counts:
    of the log that the report links to. A log without the last line of a
    run (machine "") is not the log of a machine."""
    import prose
    out = {}
    for (system, machine, kind), entry in sorted(latest_logs(rows).items(), key=lambda item: item[0]):
        if kind == "run" and machine:
            excerpt = prose.install_excerpt(entry["content"])
            if excerpt:
                out.setdefault(system, excerpt)
    return out


def write_pdf(html, path):
    """The document is one file: its fonts are data URLs. So the renderer may
    fetch nothing else - neither a file of this machine nor a URL - whatever
    the document says."""
    import weasyprint
    from weasyprint.urls import URLFetcher
    weasyprint.HTML(string=html, url_fetcher=URLFetcher(allowed_protocols=("data",))).write_pdf(path)


def entry(path, group):
    return {"group": group["group"], "short": group["group"][:8],
            "file": os.path.relpath(path, os.path.dirname(RANDOM_DIR)),
            "marker": f"random-whitepaper-{group['group']}-{data.fingerprint(group)}"}


def stored():
    """The stored groups that can have a whitepaper: (path, group). A file
    that fails the check is reported and left out; it does not stop the
    others."""
    for path in sorted(glob.glob(os.path.join(RANDOM_DIR, "results", "*", "*.json"))):
        try:
            group = data.load(path)
        except ValueError as e:
            file = os.path.relpath(path, os.path.dirname(RANDOM_DIR))
            warn(f"whitepaper: {file} fails the check, so no whitepaper is written of it: {str(e)[:300]}", file)
            continue
        if group["systems"]:
            yield path, group


def pending(days):
    """The groups of the last days that are finished."""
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
        out.append(entry(path, group))
    return out


def named(prefix):
    """The group with this id, or with an id that starts so."""
    if not re.fullmatch(r"[0-9a-f-]{8,36}", prefix):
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
    parser.add_argument("--proofreading")
    parser.add_argument("--no-proofreading", action="store_true")
    parser.add_argument("--logs-file")
    parser.add_argument("--no-logs", action="store_true")
    parser.add_argument("--sink", default=page.SINK)
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--pending", action="store_true")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--group", dest="named")
    args = parser.parse_args()

    if args.pending:
        print(json.dumps(named(args.named) if args.named else pending(args.days)))
        return
    if not args.group:
        parser.error("the group file is required")

    formats = set(args.formats.split(","))
    if formats - {"html", "pdf", "slides", "commentary"} or (len(formats) > 1 and "commentary" in formats):
        parser.error("--formats takes html, pdf and slides, or commentary alone")
    try:
        group = data.load(args.group)
    except ValueError as e:
        sys.exit(f"whitepaper: the group file fails the check: {e}")
    if not group["systems"]:
        sys.exit("whitepaper: no system of the group has a result: there is nothing to compare")
    m = data.build(group)
    os.makedirs(args.output, exist_ok=True)

    rows = []
    if args.logs_file:
        with open(args.logs_file) as f:
            rows = [json.loads(line) for line in f if line.strip()]
    elif not args.no_logs:
        rows = fetch_logs(args.sink, m["group"])
    logs = log_links(rows, m["group"])
    excerpts = install_excerpts(rows)
    note(f"whitepaper: group {m['group']}, {len(m['order'])} systems, {len(rows)} logs")

    commentary = None
    if args.commentary:
        import prose
        with open(args.commentary) as f:
            try:
                commentary = prose.checked(json.load(f), m, excerpts)
            except ValueError as e:
                sys.exit(f"whitepaper: {args.commentary}: {e}")
    elif not args.no_commentary:
        import prose
        commentary = prose.write(m, excerpts)
        with open(os.path.join(args.output, "commentary.json"), "w") as f:
            json.dump(commentary, f, indent=1, ensure_ascii=False)
    generated = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")

    def render(kinds):
        """{"report": HTML, "presentation": HTML}, with the title of m."""
        out = {}
        if "report" in kinds:
            out["report"] = paper.render(m, commentary, logs, generated)
        if "presentation" in kinds:
            import slides
            out["presentation"] = slides.render(m, commentary, logs, generated)
        return out

    # The proof-reading: of both documents, as they are before it.
    corrections = None
    if args.proofreading:
        import proofread
        with open(args.proofreading) as f:
            try:
                corrections = proofread.checked(json.load(f), m, render(("report", "presentation")), note)
            except ValueError as e:
                sys.exit(f"whitepaper: {args.proofreading}: {e}")
    elif commentary and not args.commentary and not args.no_proofreading:
        import proofread
        corrections = proofread.review(m, render(("report", "presentation")), note)
        with open(os.path.join(args.output, "proofreading.json"), "w") as f:
            json.dump(corrections, f, indent=1, ensure_ascii=False)
    if formats == {"commentary"}:
        # The logs that the commentary was checked against, for the step that
        # renders (--logs-file): it checks the commentary again.
        with open(os.path.join(args.output, "logs.jsonl"), "w") as f:
            for row in rows:
                f.write(json.dumps(row) + "\n")
        return

    kinds = [kind for kind, wanted in (("report", formats & {"html", "pdf"}), ("presentation", "slides" in formats))
             if wanted]
    if corrections:
        import proofread
        m["edited_title"] = corrections["title"]
        m["proofread"] = corrections.get("model") or "unknown"
        documents = {kind: proofread.apply(kind, source, corrections) for kind, source in render(kinds).items()}
        note(f"whitepaper: proofread by {corrections.get('model') or 'unknown'}: "
             + ("a new title, " if corrections["title"] else "")
             + f"{len(corrections['edits'])} corrections")
    else:
        documents = render(kinds)

    name = f"randomized-clickbench-{m['group'][:8]}"
    written = {}
    if "html" in formats:
        written["report"] = os.path.join(args.output, name + "-whitepaper.html")
        with open(written["report"], "w", encoding="utf-8") as f:
            f.write(documents["report"])
    if "pdf" in formats:
        written["pdf"] = os.path.join(args.output, name + "-whitepaper.pdf")
        write_pdf(documents["report"], written["pdf"])
    if "slides" in formats:
        written["slides"] = os.path.join(args.output, name + "-presentation.html")
        with open(written["slides"], "w", encoding="utf-8") as f:
            f.write(documents["presentation"])
    for path in written.values():
        note(f"whitepaper: wrote {path} ({os.path.getsize(path):,} bytes)")

    # The summary is Markdown: it gets only what has a fixed form, not the names of the systems.
    summary = [f"### Whitepaper of the group `{m['group']}`", "",
               f"{len(m['order'])} systems on {data.join_names(mm['machine'] for mm in m['machines'])}, "
               f"launched on {m['date']}.", ""]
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
