"""Validate that ClickHouse board results use official master builds."""

from __future__ import annotations

import json
import os
import re
import urllib.request
from typing import Any, Callable

from lib.github_compare import GitHubError, is_ancestor

CHECKED_ADAPTERS = ("clickhouse",)
DEFAULT_CH_REPO = "ClickHouse/ClickHouse"
DEFAULT_MASTER_REF = "master"
OFFICIAL_BUILD_MARKER = "(official build)"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def adapter_of(path: str) -> str | None:
    parts = path.replace(os.sep, "/").split("/")
    if len(parts) < 5 or parts[-4] != "results":
        return None
    return parts[-5]


def normalize_git_hash(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    return text if SHA_RE.fullmatch(text) else None


def check_data(
    data: object,
    adapter: str,
    *,
    ch_repo: str = DEFAULT_CH_REPO,
    master_ref: str = DEFAULT_MASTER_REF,
    opener: Callable[[urllib.request.Request], Any] | None = None,
) -> tuple[bool, str]:
    if adapter not in CHECKED_ADAPTERS:
        return True, ""
    if not isinstance(data, dict):
        return False, "result is not a JSON object"

    version = data.get("version")
    if not isinstance(version, str) or OFFICIAL_BUILD_MARKER not in version:
        return False, (
            f"version {version!r} carries no {OFFICIAL_BUILD_MARKER} marker, "
            "so the binary was not an official build"
        )

    git_hash = normalize_git_hash(data.get("git_hash"))
    if git_hash is None:
        return True, ""

    try:
        on_master = is_ancestor(ch_repo, git_hash, master_ref, opener=opener)
    except GitHubError as error:
        return False, f"cannot confirm {git_hash} is on {master_ref}: {error}"
    if not on_master:
        return False, (
            f"git hash {git_hash} is not an ancestor of {ch_repo}@{master_ref}"
        )
    return True, ""


def check_result(
    path: str,
    *,
    root: str = ".",
    ch_repo: str = DEFAULT_CH_REPO,
    master_ref: str = DEFAULT_MASTER_REF,
    opener: Callable[[urllib.request.Request], Any] | None = None,
) -> tuple[bool, str]:
    adapter = adapter_of(path)
    if adapter not in CHECKED_ADAPTERS:
        return True, ""
    full = path if os.path.isabs(path) else os.path.join(root, path)
    try:
        with open(full) as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError) as error:
        return False, f"result is unreadable: {error}"
    return check_data(
        data,
        adapter,
        ch_repo=ch_repo,
        master_ref=master_ref,
        opener=opener,
    )

