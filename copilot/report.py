"""Weekly status report: the rules decide the status, the LLM explains it.

The status, score and list of flagged risks are printed from the rule engine, so
the LLM can't change, drop or add to them. Risks the LLM finds in notes and
comments go in their own section and never affect the score.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from copilot.citations import (
    CITATION_RULES, CLAIMS_SCHEMA, Checker, Claim, Footnotes, Usage, _dicts, claim_to_dict, generate_checked,
)
from copilot.evidence import Evidence
from copilot.llm import LLM
from copilot.signals.rules import HealthReport

MAX_EVIDENCE_CHARS = 120_000     # about 30,000 tokens

SYSTEM = f"""\
You write the weekly status report for a software program. A rule engine has already set the status, \
the score and the list of flagged risks. You explain them. You don't change them.

Return:
- summary: 2 or 3 claims that tell an executive where the program stands and what matters most.
- risks: one entry for each source whose text starts with "Risk computed by the rule engine". Put that \
source's id in "signal". In "claims", explain why it is happening and what it affects, using comments and notes, \
not just the flag itself. In "next_step", suggest one concrete action.
- text_risks: delivery risks that notes, comments or descriptions show and that no flagged risk covers, most \
serious first. Look for work carried over again and again, promises that don't fit the plan, one person \
everything depends on, deadlines set by someone outside the team, limits that will be hit, and work called done \
that isn't. Compare every date in the sources with today's date. If someone outside the team needs an answer or a \
decision today or in the next few days, list that first as its own risk, even if a related risk is flagged. \
Leave out anything already settled. An empty list is fine.
next_step is advice. Keep it to one sentence and add no new facts or numbers.

{CITATION_RULES}"""

_RISK_FIELDS = {"claims": CLAIMS_SCHEMA, "next_step": {"type": "string"}}


def _risks_schema(key: str) -> dict:
    return {"type": "array", "items": {
        "type": "object",
        "properties": {key: {"type": "string"}, **_RISK_FIELDS},
        "required": [key, *_RISK_FIELDS],
        "additionalProperties": False,
    }}


SCHEMA = {
    "type": "object",
    "properties": {"summary": CLAIMS_SCHEMA, "risks": _risks_schema("signal"), "text_risks": _risks_schema("title")},
    "required": ["summary", "risks", "text_risks"],
    "additionalProperties": False,
}


@dataclass
class RiskNote:
    title: str
    claims: list[Claim]
    next_step: str


@dataclass
class StatusReport:
    health: HealthReport
    as_of: datetime
    summary: list[Claim]
    flagged: dict[int, RiskNote]           # position in health.signals -> explanation
    text_risks: list[RiskNote]
    usage: Usage | None = None
    dropped: list[str] = field(default_factory=list)
    left_out: int = 0                      # evidence that didn't fit in the prompt

    def to_dict(self) -> dict:
        def note(n: RiskNote | None) -> dict:
            return {"claims": [claim_to_dict(c) for c in n.claims] if n else [], "next_step": n.next_step if n else ""}
        return {
            "project": self.health.project, "as_of": self.as_of.isoformat(),
            "status": self.health.status, "score": self.health.score, "stats": self.health.stats,
            "summary": [claim_to_dict(c) for c in self.summary],
            "risks": [{**s.to_dict(), **note(self.flagged.get(i))} for i, s in enumerate(self.health.signals)],
            "text_risks": [{"title": r.title, **note(r)} for r in self.text_risks],
            "dropped_claims": self.dropped, "evidence_left_out": self.left_out,
            "usage": self.usage.to_dict() if self.usage else None,
        }


def select_evidence(evidence: list[Evidence], health: HealthReport,
                    limit: int = MAX_EVIDENCE_CHARS) -> tuple[list[Evidence], int]:
    """Fit the evidence into the prompt: computed facts, flagged items, notes, then the rest by date."""
    flagged_urls = {url for s in health.signals for url in s.evidence}

    def priority(e: Evidence) -> tuple:
        if e.kind in ("overview", "signal", "milestone"):
            rank = 0
        elif e.url in flagged_urls:
            rank = 1
        else:
            rank = 2 if e.kind == "note" else 3
        return rank, -(e.date.timestamp() if e.date and rank else 0)

    chosen, used = [], 0
    for e in sorted(evidence, key=priority):
        if used + len(e.text) > limit:
            break
        chosen.append(e)
        used += len(e.text)
    return chosen, len(evidence) - len(chosen)


def build_prompt(evidence: list[Evidence], as_of: datetime) -> str:
    return (f"Today is {as_of:%A, %B} {as_of.day}, {as_of.year}.\n\n"
            f"{Checker.for_evidence(evidence).prompt_block()}\n\nWrite the status report.")


def _read(health: HealthReport):
    def read(data: dict, checker: Checker) -> tuple[list[Claim], dict[int, RiskNote], list[RiskNote]]:
        flagged: dict[int, RiskNote] = {}
        for raw in _dicts(data.get("risks")):
            source = checker.sources.get(str(raw.get("signal", "")).strip())
            if source is None or source.kind != "signal":
                checker.problems.append(f"risk {raw.get('signal')!r} is not a flagged risk")
                continue
            position = int(source.source.split(":")[1]) - 1
            claims = checker.claims(raw.get("claims"))
            step = checker.suggestion(raw.get("next_step"), claims) if claims else ""
            flagged.setdefault(position, RiskNote(health.signals[position].summary, claims, step))
        for position, signal in enumerate(health.signals):
            if position not in flagged:
                checker.problems.append(f"flagged risk {signal.summary!r} has no entry in risks")

        text_risks = []
        for raw in _dicts(data.get("text_risks")):
            title, claims = str(raw.get("title", "")).strip(), checker.claims(raw.get("claims"))
            if not title or not claims:
                continue
            if errors := checker.text_errors(title, [c.evidence for cl in claims for c in cl.citations]):
                checker.problems.append(f"title {title!r}: {'; '.join(errors)}")
                continue
            text_risks.append(RiskNote(title, claims, checker.suggestion(raw.get("next_step"), claims)))
        return checker.claims(data.get("summary")), flagged, text_risks
    return read


def write_report(health: HealthReport, evidence: list[Evidence], llm: LLM, as_of: datetime) -> StatusReport:
    chosen, left_out = select_evidence(evidence, health)
    (summary, flagged, text_risks), problems, usage = generate_checked(
        llm, SYSTEM, build_prompt(chosen, as_of), SCHEMA, chosen, _read(health))
    return StatusReport(health, as_of, summary, flagged, text_risks, usage, problems, left_out)


def render_report(r: StatusReport) -> str:
    notes = Footnotes()
    h = r.health
    lines = [
        f"# Weekly status: {h.project}", "",
        f"**{h.status.upper()}**  |  Score {h.score}/100  |  {r.as_of:%B} {r.as_of.day}, {r.as_of.year}", "",
        f"Open issues: {h.stats['open_issues']}  |  Open PRs: {h.stats['open_prs']}  "
        f"|  Closed in last 7 days: {h.stats['closed_last_7_days']}", "",
    ]
    if r.summary:
        lines += ["## Summary", "", *(f"- {notes.mark(c)}" for c in r.summary), ""]

    def body(note: RiskNote | None) -> list[str]:
        if note is None or not note.claims:
            return ["No explanation passed the citation check.", ""]
        out = [f"- {notes.mark(c)}" for c in note.claims]
        if note.next_step:
            out.append(f"- *Suggested next step:* {note.next_step}")
        return [*out, ""]

    lines += [f"## Flagged risks ({len(h.signals)})", ""]
    if not h.signals:
        lines += ["No risks flagged.", ""]
    for i, s in enumerate(h.signals):
        lines += [f"### [{s.severity.value.upper()}] {s.summary}", ""]
        lines += [f"Evidence: {', '.join(s.evidence[:3])}", ""] if s.evidence else []
        lines += body(r.flagged.get(i))
    if r.text_risks:
        lines += [f"## Also found in notes and comments ({len(r.text_risks)})", "",
                  "Found by the AI, not by the rules. These don't affect the score.", ""]
        for note in r.text_risks:
            lines += [f"### {note.title}", "", *body(note)]
    if notes.entries:
        lines += ["## Sources", "", *notes.render(), ""]
    lines += ["---", *footer(r.usage, r.dropped)]
    if r.left_out:
        lines.append(f"{r.left_out} older pieces of evidence didn't fit and were not read.")
    return "\n".join(lines)


def footer(usage: Usage | None, dropped: list[str]) -> list[str]:
    out = []
    if usage:
        cost = usage.to_dict()["estimated_cost_usd"]
        out.append(f"Written by {usage.model} from {usage.input_tokens:,} input and {usage.output_tokens:,} "
                   "output tokens" + (f", about ${cost:.4f} at list price (free-tier use costs nothing)." if cost is not None else "."))
    if dropped:
        out.append(f"{len(dropped)} problem(s) failed the citation check and were left out.")
    return out
