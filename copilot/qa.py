"""Answer a question about the project, with a citation for every claim."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from copilot.citations import (
    CITATION_RULES, CLAIMS_SCHEMA, Checker, Claim, Footnotes, Usage, claim_to_dict, generate_checked,
)
from copilot.evidence import Evidence
from copilot.llm import LLM
from copilot.report import footer
from copilot.retrieval import Index

SYSTEM = f"""\
You answer questions about a software program from its issues, pull requests, Jira items and meeting notes.

Return:
- answered: true if the sources answer the question, false if they don't. Don't guess.
- claims: the answer, most direct point first, usually 1 to 4 claims. If answered is false, leave this empty \
or give only what the sources do say that is close to the question.

{CITATION_RULES}"""

SCHEMA = {
    "type": "object",
    "properties": {"answered": {"type": "boolean"}, "claims": CLAIMS_SCHEMA},
    "required": ["answered", "claims"],
    "additionalProperties": False,
}
NOT_FOUND = "The project's sources don't answer this."


@dataclass
class Answer:
    question: str
    answered: bool
    claims: list[Claim]
    usage: Usage | None = None
    dropped: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "question": self.question, "answered": self.answered,
            "claims": [claim_to_dict(c) for c in self.claims],
            "dropped_claims": self.dropped, "usage": self.usage.to_dict() if self.usage else None,
        }


def retrieve(question: str, index: Index, k: int = 12) -> list[Evidence]:
    """Search results, plus the computed overview so "how are we doing?" always has an answer."""
    found = index.search(question, k)
    overview = [e for e in index.evidence if e.kind == "overview" and e not in found]
    return found + overview


def build_prompt(question: str, evidence: list[Evidence], as_of: datetime) -> str:
    return (f"Today is {as_of:%A, %B} {as_of.day}, {as_of.year}.\n\n"
            f"{Checker.for_evidence(evidence).prompt_block()}\n\nQuestion: {question}")


def answer(question: str, index: Index, llm: LLM, as_of: datetime, k: int = 12) -> Answer:
    evidence = retrieve(question, index, k)

    def read(data: dict, checker: Checker) -> tuple[bool, list[Claim]]:
        return data.get("answered") is True, checker.claims(data.get("claims"))

    (answered, claims), problems, usage = generate_checked(
        llm, SYSTEM, build_prompt(question, evidence, as_of), SCHEMA, evidence, read)
    return Answer(question, answered and bool(claims), claims, usage, problems)


def render_answer(a: Answer) -> str:
    notes = Footnotes()
    lines = [] if a.answered else [NOT_FOUND, ""]
    if a.claims and not a.answered:
        lines += ["What they do say:", ""]
    lines += [notes.mark(c) for c in a.claims]
    if notes.entries:
        lines += ["", "Sources:", *notes.render()]
    return "\n".join([*lines, "", *footer(a.usage, a.dropped)]).strip()
