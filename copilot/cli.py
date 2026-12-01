"""Command-line entry point.

Examples:
    python -m copilot.cli github owner/repo
    python -m copilot.cli jira path/to/export.csv --base-url https://yourco.atlassian.net
    python -m copilot.cli fixture tests/fixtures/sample_snapshot.json
    python -m copilot.cli github owner/repo --json > report.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime

from copilot.models import ItemType, Milestone, ProjectSnapshot, WorkItem
from copilot.signals.rules import HealthReport, assess

STATUS_ICON = {"green": "GREEN", "yellow": "YELLOW", "red": "RED"}


def load_fixture(path: str) -> ProjectSnapshot:
    with open(path) as f:
        data = json.load(f)
    items = []
    for raw in data["items"]:
        raw = dict(raw)
        raw["type"] = ItemType(raw["type"])
        for key in ("created_at", "updated_at", "closed_at"):
            raw[key] = datetime.fromisoformat(raw[key]) if raw.get(key) else None
        items.append(WorkItem(**raw))
    milestones = [
        Milestone(**{**m, "due_on": datetime.fromisoformat(m["due_on"]) if m.get("due_on") else None})
        for m in data.get("milestones", [])
    ]
    return ProjectSnapshot(name=data["name"], items=items, milestones=milestones)


def render_markdown(report: HealthReport) -> str:
    lines = [
        f"# Program health: {report.project}",
        "",
        f"**Status:** {STATUS_ICON[report.status]}  |  **Score:** {report.score}/100",
        "",
        f"Open issues: {report.stats['open_issues']}  |  Open PRs: {report.stats['open_prs']}  "
        f"|  Closed in last 7 days: {report.stats['closed_last_7_days']}",
        "",
        f"## Risks ({len(report.signals)})",
        "",
    ]
    if not report.signals:
        lines.append("No risks detected.")
    for s in report.signals:
        lines.append(f"- **[{s.severity.value.upper()}]** {s.summary}")
        for ev in s.evidence[:3]:
            lines.append(f"    - {ev}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="Print JSON instead of Markdown")
    common.add_argument("--now", help="ISO datetime to evaluate against (for repeatable demos)")

    parser = argparse.ArgumentParser(prog="copilot", description="Program Health Copilot")
    sub = parser.add_subparsers(dest="source", required=True)

    gh = sub.add_parser("github", parents=[common], help="Analyze a GitHub repo (owner/repo)")
    gh.add_argument("repo")
    gh.add_argument("--since", help="ISO date, only items updated after this")

    jr = sub.add_parser("jira", parents=[common], help="Analyze a Jira CSV export")
    jr.add_argument("path")
    jr.add_argument("--base-url", default="")

    fx = sub.add_parser("fixture", parents=[common], help="Analyze a saved JSON snapshot")
    fx.add_argument("path")

    args = parser.parse_args(argv)

    if args.source == "github":
        from copilot.ingest.github import load_repo
        snap = load_repo(args.repo, token=os.environ.get("GITHUB_TOKEN"), since=args.since)
    elif args.source == "jira":
        from copilot.ingest.jira_csv import load_jira_csv
        snap = load_jira_csv(args.path, base_url=args.base_url)
    else:
        snap = load_fixture(args.path)

    now = datetime.fromisoformat(args.now) if args.now else None
    report = assess(snap, now=now)
    print(json.dumps(report.to_dict(), indent=2) if args.json else render_markdown(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
