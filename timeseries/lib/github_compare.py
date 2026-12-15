"""One GitHub commit-comparison client for the schedulers and the collector.

``compare_status`` returns the ``status`` field of the compare API:
``identical``, ``ahead``, ``behind`` or ``diverged``. ``ahead`` means the
head is ahead of the base, so the base is an ancestor of the head.
``is_ancestor`` reads that as a yes/no answer.

A caller that decides whether to publish a result or to dispatch a
machine must be able to tell "the commit is not on that branch" from "the
API did not answer". ``GitHubNotFound`` carries the first case and plain
``GitHubError`` the second.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

ANCESTOR_STATUSES = frozenset({"ahead", "identical"})


class GitHubError(RuntimeError):
    """A GitHub response that cannot be trusted for a publish decision."""


class GitHubNotFound(GitHubError):
    """GitHub returned HTTP 404 for a compare or object lookup."""


def github_token(token: str | None = None) -> str | None:
    return token or os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")


def get_json(
    url: str,
    *,
    token: str | None = None,
    opener: Callable[[urllib.request.Request], Any] | None = None,
    user_agent: str = "timeseries",
) -> Any:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": user_agent,
    }
    resolved = github_token(token)
    if resolved:
        headers["Authorization"] = f"Bearer {resolved}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with (opener or urllib.request.urlopen)(request) as response:
            body = response.read()
            status = getattr(response, "status", 200)
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace") if error.fp else ""
        if error.code == 404:
            raise GitHubNotFound(f"GET {url} returned 404: {detail}") from error
        raise GitHubError(f"GET {url} returned {error.code}: {detail}") from error
    except urllib.error.URLError as error:
        raise GitHubError(f"GET {url} failed: {error}") from error
    if status == 404:
        raise GitHubNotFound(f"GET {url} returned 404")
    if status >= 400:
        raise GitHubError(f"GET {url} returned {status}")
    try:
        return json.loads(body.decode("utf-8"))
    except json.JSONDecodeError as error:
        raise GitHubError(f"GET {url} returned invalid JSON") from error


def compare_url(repo: str, base: str, head: str, *, per_page: int | None = None) -> str:
    encoded_base = urllib.parse.quote(base, safe="")
    encoded_head = urllib.parse.quote(head, safe="")
    url = (
        f"https://api.github.com/repos/{repo}/compare/"
        f"{encoded_base}...{encoded_head}"
    )
    if per_page is not None:
        url = f"{url}?per_page={per_page}"
    return url


def compare_status(
    repo: str,
    base: str,
    head: str,
    *,
    token: str | None = None,
    opener: Callable[[urllib.request.Request], Any] | None = None,
) -> str:
    payload = get_json(compare_url(repo, base, head), token=token, opener=opener)
    status = payload.get("status") if isinstance(payload, dict) else None
    if not isinstance(status, str) or not status:
        raise GitHubError(f"compare {base}...{head} returned no status")
    return status


def is_ancestor(
    repo: str,
    commit: str,
    tip: str,
    *,
    token: str | None = None,
    opener: Callable[[urllib.request.Request], Any] | None = None,
) -> bool:
    try:
        status = compare_status(repo, commit, tip, token=token, opener=opener)
    except GitHubNotFound:
        return False
    return status in ANCESTOR_STATUSES
