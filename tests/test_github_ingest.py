"""GitHub loader tests use a fake HTTP session, so they run offline and in CI."""

from copilot.ingest.github import GitHubClient, load_repo, normalize_item
from copilot.models import ItemType


class FakeResponse:
    def __init__(self, payload, next_url=None):
        self._payload = payload
        self.links = {"next": {"url": next_url}} if next_url else {}

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, routes):
        self.routes = routes          # url -> FakeResponse
        self.headers = {}
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append(url)
        return self.routes[url]


ISSUE = {
    "number": 7, "title": "Crash on login", "html_url": "https://github.com/o/r/issues/7",
    "state": "open", "created_at": "2026-11-01T00:00:00Z", "updated_at": "2026-11-02T00:00:00Z",
    "closed_at": None, "assignees": [{"login": "dana"}], "labels": [{"name": "P0"}],
    "milestone": {"title": "v1"},
}
PR = {
    "number": 8, "title": "Fix crash", "html_url": "https://github.com/o/r/pull/8",
    "state": "open", "created_at": "2026-11-03T00:00:00Z", "updated_at": "2026-11-03T00:00:00Z",
    "assignees": [], "labels": [], "draft": True, "pull_request": {"url": "..."},
}

BASE = "https://api.github.com/repos/o/r"


def test_normalize_issue_and_pr():
    issue = normalize_item(ISSUE, "o/r")
    assert issue.id == "github:o/r#7"
    assert issue.type is ItemType.ISSUE
    assert issue.assignees == ["dana"]
    assert issue.is_blocker                      # "P0" label counts as a blocker
    assert issue.milestone == "v1"
    assert issue.created_at.tzinfo is not None

    pr = normalize_item(PR, "o/r")
    assert pr.type is ItemType.PULL_REQUEST
    assert pr.is_draft


def test_load_repo_follows_pagination_and_counts_reopens():
    session = FakeSession({
        f"{BASE}/issues": FakeResponse([ISSUE], next_url=f"{BASE}/issues?page=2"),
        f"{BASE}/issues?page=2": FakeResponse([PR]),
        f"{BASE}/issues/7/events": FakeResponse([{"event": "closed"}, {"event": "reopened"}]),
        f"{BASE}/milestones": FakeResponse([{
            "title": "v1", "due_on": "2026-12-01T00:00:00Z", "open_issues": 3,
            "closed_issues": 1, "html_url": "https://github.com/o/r/milestone/1",
        }]),
    })
    snap = load_repo("o/r", client=GitHubClient(session=session))

    assert [i.id for i in snap.items] == ["github:o/r#7", "github:o/r#8"]
    assert snap.items[0].reopen_count == 1
    assert snap.milestones[0].percent_complete == 25.0
    # PRs never trigger an events call
    assert f"{BASE}/issues/8/events" not in session.calls


def test_token_sets_auth_header():
    client = GitHubClient(token="abc", session=FakeSession({}))
    assert client.session.headers["Authorization"] == "Bearer abc"
