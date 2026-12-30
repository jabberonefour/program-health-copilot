"""Load a Jira CSV export (Issues > Export > CSV, all fields) into WorkItems.

Jira column names vary by instance, so each field tries several aliases.
Fields with several values, such as labels and sprints, are exported as
repeated columns with the same name, so every column is kept.
"""

from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path
from typing import Iterator, TextIO

from copilot.models import Comment, ItemType, ProjectSnapshot, WorkItem

DONE_STATUSES = {"done", "closed", "resolved", "complete", "completed", "won't do"}

ALIASES = {
    "key": ["Issue key", "Key"],
    "title": ["Summary", "Title"],
    "status": ["Status"],
    "assignee": ["Assignee"],
    "priority": ["Priority"],
    "labels": ["Labels"],
    "created": ["Created"],
    "updated": ["Updated"],
    "resolved": ["Resolved", "Resolution date"],
    "sprint": ["Sprint", "Fix Version/s", "Fix versions"],
    "description": ["Description"],
    "comments": ["Comment", "Comments"],
}

DATE_FORMATS = ("%d/%b/%y %I:%M %p", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%m/%d/%Y %H:%M")


def _rows(f: TextIO) -> Iterator[dict[str, list[str]]]:
    """Yield each row as column name -> non-blank values (csv.DictReader keeps only the last)."""
    reader = csv.reader(f)
    header = next(reader, [])
    for values in reader:
        row: dict[str, list[str]] = {}
        for name, value in zip(header, values):
            if value.strip():
                row.setdefault(name, []).append(value.strip())
        yield row


def _get_all(row: dict[str, list[str]], field: str) -> list[str]:
    for name in ALIASES[field]:
        if row.get(name):
            return row[name]
    return []


def _get(row: dict[str, list[str]], field: str) -> str:
    """Return the last value, which for sprints is the most recent one."""
    values = _get_all(row, field)
    return values[-1] if values else ""


def _parse_date(value: str) -> datetime | None:
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def _parse_comment(value: str) -> Comment:
    """Jira exports a comment as "date;author;text". Anything else is kept as plain text."""
    parts = value.split(";", 2)
    if len(parts) == 3 and (when := _parse_date(parts[0].strip())):
        return Comment(author=parts[1].strip(), created_at=when, body=parts[2].strip())
    return Comment(author="", created_at=None, body=value)


def load_jira_csv(path: str | Path, base_url: str = "", project_name: str = "jira") -> ProjectSnapshot:
    items: list[WorkItem] = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in _rows(f):
            key = _get(row, "key")
            if not key:
                continue
            created = _parse_date(_get(row, "created"))
            updated = _parse_date(_get(row, "updated")) or created
            labels = " ".join(_get_all(row, "labels")).split()
            priority = _get(row, "priority")
            if priority:
                labels.append(priority)
            assignee = _get(row, "assignee")
            status = _get(row, "status")
            items.append(WorkItem(
                id=f"jira:{key}",
                source="jira",
                type=ItemType.ISSUE,
                title=_get(row, "title"),
                url=f"{base_url.rstrip('/')}/browse/{key}" if base_url else key,
                state="closed" if status.lower() in DONE_STATUSES else "open",
                created_at=created,
                updated_at=updated,
                closed_at=_parse_date(_get(row, "resolved")),
                assignees=[assignee] if assignee and assignee.lower() != "unassigned" else [],
                labels=labels,
                milestone=_get(row, "sprint") or None,
                body=_get(row, "description"),
                comments=[_parse_comment(c) for c in _get_all(row, "comments")],
            ))
    return ProjectSnapshot(name=project_name, items=items)
