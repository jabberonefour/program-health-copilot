"""Load issues, pull requests and milestones from the GitHub REST API.

Usage:
    snapshot = load_repo("owner/repo", token=os.environ.get("GITHUB_TOKEN"))

A token is optional for public repos but raises the rate limit from 60 to
5,000 requests per hour, so set GITHUB_TOKEN in your .env.
"""

from __future__ import annotations

from datetime import datetime
from typing import Iterator

import requests

from copilot.models import Comment, ItemType, Milestone, ProjectSnapshot, WorkItem

API = "https://api.github.com"


def _parse_dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


class GitHubClient:
    def __init__(self, token: str | None = None, session: requests.Session | None = None):
        self.session = session or requests.Session()
        self.session.headers.update({
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })
        if token:
            self.session.headers["Authorization"] = f"Bearer {token}"

    def paginate(self, path: str, params: dict | None = None, max_pages: int = 10) -> Iterator[dict]:
        url = f"{API}{path}"
        params = {"per_page": 100, **(params or {})}
        for _ in range(max_pages):
            resp = self.session.get(url, params=params, timeout=30)
            resp.raise_for_status()
            yield from resp.json()
            next_link = resp.links.get("next", {}).get("url")
            if not next_link:
                break
            url, params = next_link, None  # next link already carries the query string


def normalize_item(raw: dict, repo: str, pr_draft: dict[int, bool] | None = None) -> WorkItem:
    """Convert one GitHub /issues record (issue or PR) into a WorkItem."""
    is_pr = "pull_request" in raw
    number = raw["number"]
    return WorkItem(
        id=f"github:{repo}#{number}",
        source="github",
        type=ItemType.PULL_REQUEST if is_pr else ItemType.ISSUE,
        title=raw["title"],
        url=raw["html_url"],
        state=raw["state"],
        created_at=_parse_dt(raw["created_at"]),
        updated_at=_parse_dt(raw["updated_at"]),
        closed_at=_parse_dt(raw.get("closed_at")),
        assignees=[a["login"] for a in raw.get("assignees") or []],
        labels=[lbl["name"] for lbl in raw.get("labels") or []],
        milestone=(raw.get("milestone") or {}).get("title"),
        is_draft=bool(raw.get("draft") or (pr_draft or {}).get(number, False)),
        body=raw.get("body") or "",
    )


def normalize_milestone(raw: dict) -> Milestone:
    return Milestone(
        title=raw["title"],
        due_on=_parse_dt(raw.get("due_on")),
        open_items=raw.get("open_issues", 0),
        closed_items=raw.get("closed_issues", 0),
        url=raw.get("html_url", ""),
    )


def count_reopens(client: GitHubClient, repo: str, number: int) -> int:
    events = client.paginate(f"/repos/{repo}/issues/{number}/events", max_pages=3)
    return sum(1 for e in events if e.get("event") == "reopened")


def attach_comments(client: GitHubClient, repo: str, items: list[WorkItem], since: str | None = None) -> None:
    """Add issue and PR conversation comments, newest 1,000 for the whole repo.

    One repo-wide listing costs at most 10 requests, however many items there are.
    Inline code review comments live on another endpoint and are not read.
    """
    by_number = {item.id.rsplit("#", 1)[1]: item for item in items}
    params = {"sort": "updated", "direction": "desc"}
    if since:
        params["since"] = since
    for raw in client.paginate(f"/repos/{repo}/issues/comments", params):
        item = by_number.get(raw["issue_url"].rsplit("/", 1)[1])
        if item:
            item.comments.append(Comment(
                author=(raw.get("user") or {}).get("login", "ghost"),
                created_at=_parse_dt(raw["created_at"]),
                body=raw.get("body") or "",
            ))
    for item in items:
        item.comments.sort(key=lambda c: c.created_at)


def load_repo(
    repo: str,
    token: str | None = None,
    since: str | None = None,
    reopen_check_limit: int = 50,
    client: GitHubClient | None = None,
    include_comments: bool = False,
) -> ProjectSnapshot:
    """Fetch a repo's issues, PRs and milestones as a ProjectSnapshot.

    reopen_check_limit caps how many recently updated issues get an extra
    events call (to count reopens), which keeps API usage predictable.
    """
    client = client or GitHubClient(token)
    params = {"state": "all", "sort": "updated", "direction": "desc"}
    if since:
        params["since"] = since

    items = [normalize_item(raw, repo) for raw in client.paginate(f"/repos/{repo}/issues", params)]

    checked = 0
    for item in items:
        if item.type is ItemType.ISSUE and checked < reopen_check_limit:
            number = int(item.id.rsplit("#", 1)[1])
            item.reopen_count = count_reopens(client, repo, number)
            checked += 1

    if include_comments:
        attach_comments(client, repo, items, since)

    milestones = [
        normalize_milestone(m)
        for m in client.paginate(f"/repos/{repo}/milestones", {"state": "open"})
    ]
    return ProjectSnapshot(name=repo, items=items, milestones=milestones)
