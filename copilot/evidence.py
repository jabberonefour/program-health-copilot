"""Turn a project into small, citable pieces of text.

Everything the LLM is allowed to cite is an Evidence record: an issue, a PR, a
milestone, a section of a meeting note, or a risk the rule engine computed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from copilot.ingest.notes import Note
from copilot.models import ProjectSnapshot, WorkItem
from copilot.signals.rules import HealthReport, _utc

MAX_CHARS = 1500


@dataclass(frozen=True)
class Evidence:
    source: str                  # id of the item or note, shared by all of its pieces
    kind: str                    # "item" | "milestone" | "note" | "signal" | "overview"
    title: str
    url: str                     # link, or a file path for notes
    text: str
    date: datetime | None = None


def _pack(header: str, blocks: list[str]) -> list[str]:
    """Join blocks into pieces of about MAX_CHARS, repeating the header on each."""
    pieces, current = [], ""
    for block in blocks:
        while len(block) > MAX_CHARS:                     # one very long paragraph
            cut = block.rfind(" ", 0, MAX_CHARS)
            cut = cut if cut > 0 else MAX_CHARS
            blocks_head, block = block[:cut], block[cut:].lstrip()
            if current:
                pieces.append(current)
                current = ""
            pieces.append(blocks_head)
        if current and len(current) + len(block) > MAX_CHARS:
            pieces.append(current)
            current = ""
        current = f"{current}\n{block}" if current else block
    if current or not pieces:
        pieces.append(current)
    return [f"{header}\n{piece}".strip() for piece in pieces]


def _day(dt: datetime | None) -> str:
    return dt.date().isoformat() if dt else "unknown"


def _item_evidence(item: WorkItem) -> list[Evidence]:
    ref = item.id.split(":", 1)[1]
    kind = "Pull request" if item.type.value == "pull_request" else "Issue"
    facts = [
        f"{kind} {ref}: {item.title}",
        f"State: {item.state}{' (draft)' if item.is_draft else ''}. "
        f"Assigned to: {', '.join(item.assignees) or 'nobody'}. "
        f"Labels: {', '.join(item.labels) or 'none'}. Milestone: {item.milestone or 'none'}.",
        f"Created {_day(item.created_at)}. Last updated {_day(item.updated_at)}."
        + (f" Closed {_day(item.closed_at)}." if item.closed_at else "")
        + (f" Reopened {item.reopen_count} time(s)." if item.reopen_count else ""),
    ]
    blocks = [p for p in item.body.split("\n\n") if p.strip()]
    for c in item.comments:
        blocks.append(f"Comment by {c.author or 'unknown'} on {_day(c.created_at)}: {c.body}")
    return [
        Evidence(item.id, "item", f"{ref}: {item.title}", item.url, text, _utc(item.updated_at))
        for text in _pack("\n".join(facts), blocks)
    ]


def _note_evidence(note: Note) -> list[Evidence]:
    """One piece per "## " section, so a citation points at a part of the note."""
    out = []
    for section in re.split(r"^(?=##\s)", note.text, flags=re.M):
        heading = re.match(r"##\s+(.+)", section)
        body = section[heading.end():] if heading else re.sub(r"^#\s+.+\n?", "", section, count=1)
        lines = [line for line in body.splitlines() if line.strip()]
        if not lines:
            continue
        title = f"{note.title} ({heading.group(1).strip()})" if heading else note.title
        out += [Evidence(note.id, "note", title, note.id, text, _utc(note.date))
                for text in _pack(title, lines)]
    return out


def build_evidence(snap: ProjectSnapshot, notes: list[Note], report: HealthReport) -> list[Evidence]:
    stats = report.stats
    out = [Evidence(
        "overview", "overview", "Computed project health", "",
        f"Computed by the rule engine for {snap.name}.\n"
        f"Status: {report.status}. Health score: {report.score} out of 100. "
        f"Risks flagged: {len(report.signals)}.\n"
        f"Open issues: {stats['open_issues']}. Open pull requests: {stats['open_prs']}. "
        f"Closed in the last 7 days: {stats['closed_last_7_days']}.",
    )]
    titles = {i.url: f"{i.id.split(':', 1)[1]} ({i.title})" for i in snap.items}
    for n, s in enumerate(report.signals, 1):
        backing = "; ".join(titles.get(url, url) for url in s.evidence)
        out.append(Evidence(
            f"signal:{n}", "signal", f"Rule engine: {s.rule}", s.evidence[0] if s.evidence else "",
            f"Risk computed by the rule engine ({s.rule}, {s.severity.value} severity).\n"
            f"{s.summary}\nBased on: {backing}",
        ))
    for m in snap.milestones:
        out.append(Evidence(
            f"milestone:{m.title}", "milestone", f"Milestone: {m.title}", m.url,
            f"Milestone: {m.title}\nDue {_day(m.due_on)}. {m.open_items} open, {m.closed_items} closed, "
            f"{m.percent_complete}% done.",
        ))
    for item in snap.items:
        out += _item_evidence(item)
    for note in notes:
        out += _note_evidence(note)
    return out
