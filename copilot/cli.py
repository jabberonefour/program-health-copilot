"""Command-line entry point.

Examples:
    python -m copilot.cli github owner/repo
    python -m copilot.cli jira path/to/export.csv --base-url https://yourco.atlassian.net
    python -m copilot.cli fixture tests/fixtures/sample_snapshot.json
    python -m copilot.cli github owner/repo --json > report.json
    python -m copilot.cli report --repo owner/repo --notes notes/
    python -m copilot.cli ask "What is blocking launch?" --repo owner/repo --notes notes/
    python -m copilot.cli serve
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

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


def load_sources(args: argparse.Namespace) -> tuple[ProjectSnapshot, list]:
    """Combine every source named on the command line into one project."""
    from copilot.ingest.notes import attach_threads, load_notes
    snaps = []
    if args.repo:
        from copilot.ingest.github import load_repo
        snaps.append(load_repo(args.repo, token=os.environ.get("GITHUB_TOKEN"), since=args.since,
                               include_comments=True))
    if args.snapshot:
        snaps.append(load_fixture(args.snapshot))
    if args.jira:
        from copilot.ingest.jira_csv import load_jira_csv
        snaps.append(load_jira_csv(args.jira, base_url=args.base_url))
    snap = ProjectSnapshot(
        name=args.name or (snaps[0].name if snaps else "project"),
        items=[i for s in snaps for i in s.items],
        milestones=[m for s in snaps for m in s.milestones],
    )
    if args.threads:
        attach_threads(args.threads, snap)
    return snap, load_notes(args.notes) if args.notes else []


def run_ai(args: argparse.Namespace) -> int:
    from copilot import qa, report as status
    from copilot.evidence import build_evidence
    from copilot.llm import GeminiEmbedder, make_llm
    from copilot.retrieval import Index

    now = datetime.fromisoformat(args.now) if args.now else datetime.now(timezone.utc)
    snap, notes = load_sources(args)
    health = assess(snap, now=now)
    evidence = build_evidence(snap, notes, health)

    if args.source == "report":
        if args.dry_run:
            chosen, _ = status.select_evidence(evidence, health)
            print(f"{status.SYSTEM}\n\n{status.build_prompt(chosen, now)}")
            return 0
        result = status.write_report(health, evidence, make_llm(args.model), now)
        text = status.render_report(result)
        if args.save:
            path = Path(args.save)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(result.to_dict(), indent=2) + "\n", encoding="utf-8")
            print(f"Saved to {path}", file=sys.stderr)
    else:
        if args.dry_run:
            for n, e in enumerate(qa.retrieve(args.question, Index(evidence)), 1):
                print(f"{n}. {e.title}" + (f": {e.url}" if e.url else ""))
            return 0
        llm = make_llm(args.model)
        index = Index(evidence, None if args.keyword_only else GeminiEmbedder())
        result = qa.answer(args.question, index, llm, now)
        text = qa.render_answer(result)
    print(json.dumps(result.to_dict(), indent=2) if args.json else text)
    return 0


def use_demo(args: argparse.Namespace) -> None:
    """Point every source at the invented booking-app project."""
    from copilot.web import demo
    for key, value in demo.SOURCES.items():
        setattr(args, key, value)


def run_server(args: argparse.Namespace) -> int:
    import uvicorn

    from copilot.llm import GeminiEmbedder, make_llm
    from copilot.web import demo
    from copilot.web.app import create_app

    now = datetime.fromisoformat(args.now) if args.now else datetime.now(timezone.utc)
    snap, notes = load_sources(args)
    report = Path(args.report) if args.report else demo.REPORT if args.demo else None
    app = create_app(snap, notes, now, report_path=report, make_llm=lambda: make_llm(args.model),
                     make_embedder=None if args.keyword_only else GeminiEmbedder,
                     suggestions=demo.SUGGESTIONS if args.demo else None, sample=args.demo)
    print(f"Open http://localhost:{args.port} in your browser. Press Control+C here to stop.", flush=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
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

    ai = argparse.ArgumentParser(add_help=False)
    ai.add_argument("--repo", help="Live GitHub repo (owner/repo)")
    ai.add_argument("--since", help="ISO date, only GitHub items updated after this")
    ai.add_argument("--snapshot", help="Saved GitHub snapshot (JSON), instead of --repo")
    ai.add_argument("--threads", help="Saved descriptions and comments (JSON) for the snapshot")
    ai.add_argument("--jira", help="Jira CSV export")
    ai.add_argument("--base-url", default="", help="Jira site, for links")
    ai.add_argument("--notes", help="Folder of meeting notes (.md or .txt)")
    ai.add_argument("--name", help="Project name to show")
    ai.add_argument("--model", choices=["gemini", "claude"], default="gemini")
    ai.add_argument("--demo", action="store_true", help="Use the invented booking-app project")

    dry = argparse.ArgumentParser(add_help=False)
    dry.add_argument("--dry-run", action="store_true",
                     help="No model call: report prints the prompt, ask prints the sources it would read")

    rep = sub.add_parser("report", parents=[common, ai, dry], help="Write a cited status report")
    rep.add_argument("--save", metavar="PATH", help="Also save the report as JSON, for the dashboard")
    ask = sub.add_parser("ask", parents=[common, ai, dry], help="Answer a question with citations")
    ask.add_argument("question")
    ask.add_argument("--keyword-only", action="store_true", help="Search without embeddings")

    web = sub.add_parser("serve", parents=[ai], help="Open the dashboard and chat pages on this computer")
    web.add_argument("--now", help="ISO datetime to evaluate against")
    web.add_argument("--report", metavar="PATH", help="Report saved with `report --save`")
    web.add_argument("--keyword-only", action="store_true", help="Search without embeddings")
    web.add_argument("--host", default="127.0.0.1", help="Default: only this computer can connect")
    web.add_argument("--port", type=int, default=8000)

    args = parser.parse_args(argv)
    if args.source in ("report", "ask", "serve"):
        named = args.repo or args.snapshot or args.jira or args.notes
        if args.demo and named:
            parser.error("--demo brings its own sources, so don't name others with it")
        if not named and args.source == "serve":
            args.demo = True
        if args.demo:
            use_demo(args)
        elif not named:
            parser.error("name at least one source: --repo, --snapshot, --jira or --notes, or use --demo")
        if args.source == "serve":
            return run_server(args)
        from copilot.llm import LLMError
        try:
            return run_ai(args)
        except LLMError as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1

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
