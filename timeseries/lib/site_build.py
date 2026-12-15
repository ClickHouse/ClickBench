#!/usr/bin/env python3
"""Build the ClickBench timeseries UI from adapter result JSON files.

Copies the page sources (SITE_FILES) into --out and writes per-size
dashboard.json plus sizes.json. With --out . the data is written next to the
sources: that is the board published at benchmark.clickhouse.com/timeseries/,
rebuilt by the "Build the website" workflow.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
from lib.compare import (
    board_machines,
    build_matrix,
    discover_results,
    render_dashboard,
    render_leaderboard,
    render_size_redirect,
    write_sizes_catalog,
)
from lib.query_runner import parse_queries
from lib.scale_size import SIZE_ORDER, load_size_config
from lib.series_matched import count_matched_series


# The page sources, at the root next to the adapter directories.
SITE_FILES = ("index.html", "app.js", "styles.css", "compare.html", "compare.js")


def building_in_place(root, out_dir):
    return os.path.isdir(out_dir) and os.path.samefile(root, out_dir)


def copy_site_sources(root, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    copied = []
    if building_in_place(root, out_dir):
        # The sources are already there.
        return copied
    for name in SITE_FILES:
        path = os.path.join(root, name)
        if not os.path.isfile(path):
            raise SystemExit(f"ERROR: missing site source: {path}")
        dest = os.path.join(out_dir, name)
        shutil.copy2(path, dest)
        copied.append(dest)
    return copied


def build_size(root, out_dir, size, eps, rel_eps, queries):
    cfg = load_size_config(size)
    machines = board_machines(root, size, cfg["machine"])
    results = discover_results(root, machines, size)
    if not results:
        return None
    rows, _errors, _mismatches, _cross, ref_name = build_matrix(
        results, eps, rel_eps
    )
    board = render_leaderboard(results, rows, ref_name)
    board["size"] = size
    series_matched = count_matched_series(cfg["scale"], queries, cfg["step"])
    dashboard = render_dashboard(results, rows, board, root, series_matched)
    size_dir = os.path.join(out_dir, size)
    os.makedirs(size_dir, exist_ok=True)
    dash_path = os.path.join(size_dir, "dashboard.json")
    html_path = os.path.join(size_dir, "index.html")
    with open(dash_path, "w") as f:
        json.dump(dashboard, f, indent=2, sort_keys=True)
        f.write("\n")
    with open(html_path, "w") as f:
        f.write(render_size_redirect(size))
    return dash_path, html_path


def build_site(root, out_dir, eps=1e-6, rel_eps=1e-9):
    copied = copy_site_sources(root, out_dir)
    written = list(copied)
    queries = parse_queries(os.path.join(root, "queries.promql"))
    for size in SIZE_ORDER:
        built = build_size(root, out_dir, size, eps, rel_eps, queries)
        if built:
            written.extend(built)
    sizes_path, index_md_path, catalog = write_sizes_catalog(out_dir)
    written.extend([sizes_path, index_md_path])
    if not building_in_place(root, out_dir):
        # In place, the site is part of ClickBench's, where only a .nojekyll at
        # the repository root would count.
        nojekyll = os.path.join(out_dir, ".nojekyll")
        open(nojekyll, "a").close()
        written.append(nojekyll)
    return written, catalog


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=".", help="repository root")
    ap.add_argument(
        "--out",
        default="site-dist",
        help="output directory (gitignored; default: site-dist)",
    )
    ap.add_argument("--eps", type=float, default=1e-6)
    ap.add_argument("--eps-rel", type=float, default=1e-9)
    args = ap.parse_args()
    root = os.path.abspath(args.root)
    out_dir = args.out
    if not os.path.isabs(out_dir):
        out_dir = os.path.join(root, out_dir)
    written, catalog = build_site(root, out_dir, args.eps, args.eps_rel)
    print(f"wrote {len(written)} files under {out_dir}", file=sys.stderr)
    print(f"{len(catalog)} published size(s)", file=sys.stderr)
    for path in written:
        print(path)


if __name__ == "__main__":
    main()
