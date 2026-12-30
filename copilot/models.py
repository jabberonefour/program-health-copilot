"""Normalized data model shared by every ingest source and the signal engine.

Every source (GitHub, Jira CSV, ...) is converted into WorkItem and Milestone
records, so the risk rules never need to know where the data came from.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum


class ItemType(str, Enum):
    ISSUE = "issue"
    PULL_REQUEST = "pull_request"


class Severity(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


@dataclass
class Comment:
    author: str
    created_at: datetime | None
    body: str


@dataclass
class WorkItem:
    id: str                      # e.g. "github:owner/repo#123" or "jira:PROJ-42"
    source: str                  # "github" | "jira"
    type: ItemType
    title: str
    url: str
    state: str                   # "open" | "closed"
    created_at: datetime
    updated_at: datetime
    closed_at: datetime | None = None
    assignees: list[str] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)
    milestone: str | None = None
    reopen_count: int = 0
    is_draft: bool = False
    body: str = ""
    comments: list[Comment] = field(default_factory=list)

    @property
    def is_open(self) -> bool:
        return self.state == "open"

    @property
    def is_blocker(self) -> bool:
        blocker_words = ("blocker", "blocking", "p0", "critical", "sev1", "highest")
        return any(any(w in label.lower() for w in blocker_words) for label in self.labels)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["type"] = self.type.value
        for key in ("created_at", "updated_at", "closed_at"):
            d[key] = d[key].isoformat() if d[key] else None
        for comment in d["comments"]:
            comment["created_at"] = comment["created_at"].isoformat() if comment["created_at"] else None
        return d


@dataclass
class Milestone:
    title: str
    due_on: datetime | None
    open_items: int
    closed_items: int
    url: str = ""

    @property
    def percent_complete(self) -> float:
        total = self.open_items + self.closed_items
        return 100.0 if total == 0 else round(100 * self.closed_items / total, 1)


@dataclass
class RiskSignal:
    rule: str                    # machine name of the rule that fired
    severity: Severity
    summary: str                 # one-line, human-readable
    evidence: list[str]          # URLs or item ids that back the claim

    def to_dict(self) -> dict:
        d = asdict(self)
        d["severity"] = self.severity.value
        return d


@dataclass
class ProjectSnapshot:
    """Everything the engine knows about one project at one point in time."""

    name: str
    items: list[WorkItem]
    milestones: list[Milestone] = field(default_factory=list)
