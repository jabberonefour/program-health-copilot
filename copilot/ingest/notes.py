"""Load meeting notes and saved issue threads, the text the risk rules can't read."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from copilot.models import Comment, ProjectSnapshot

NOTE_SUFFIXES = {".md", ".txt"}


@dataclass
class Note:
    id: str                      # "notes/2026-12-16-weekly-sync.md"
    title: str
    text: str
    date: datetime | None = None


def load_notes(folder: str | Path) -> list[Note]:
    """Read every .md and .txt file directly inside a folder, oldest first."""
    folder = Path(folder)
    if not folder.is_dir():
        raise NotADirectoryError(f"Notes folder not found: {folder}")
    notes = []
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() not in NOTE_SUFFIXES or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8-sig")
        heading = re.search(r"^#\s+(.+)$", text, re.M)
        dated = re.search(r"\d{4}-\d{2}-\d{2}", path.name)
        notes.append(Note(
            id=f"{folder.name}/{path.name}",
            title=heading.group(1).strip() if heading else path.stem,
            text=text,
            date=datetime.fromisoformat(dated.group()) if dated else None,
        ))
    return notes


def attach_threads(path: str | Path, snap: ProjectSnapshot) -> None:
    """Add saved descriptions and comments to a snapshot's items, matched by id."""
    items = {item.id: item for item in snap.items}
    for thread in json.loads(Path(path).read_text(encoding="utf-8")):
        item = items.get(thread["id"])
        if item is None:
            continue
        item.body = thread.get("body", "")
        item.comments = [
            Comment(c["author"], datetime.fromisoformat(c["created_at"]), c["body"])
            for c in thread.get("comments", [])
        ]
