"""The dashboard and chat pages, and the small JSON API behind them.

Opening the dashboard never calls a model. The status and the flagged risks come
from the rule engine, and the written explanations come from a saved report
(`report --save`), because writing one takes minutes. Only a chat question calls
a model.
"""

from __future__ import annotations

import json
import logging
import os
from collections import Counter
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from copilot import qa
from copilot.evidence import Evidence, build_evidence
from copilot.ingest.notes import Note
from copilot.llm import LLM, LLMError
from copilot.models import ProjectSnapshot, Severity
from copilot.retrieval import Embedder, Index
from copilot.signals.rules import PENALTY, HealthReport, assess

STATIC = Path(__file__).parent / "static"
MAX_QUESTION_CHARS = 500
log = logging.getLogger(__name__)


class Question(BaseModel):
    question: str = Field(max_length=MAX_QUESTION_CHARS)


def model_ready() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_CLOUD_PROJECT"))


def load_saved_report(path: Path | None, health: HealthReport, now: datetime) -> tuple[dict | None, str]:
    """A saved report, and "ready", "missing" or "outdated". A report about other data is never shown."""
    if path is None or not path.is_file():
        return None, "missing"
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        same = (saved["project"], saved["status"], saved["score"], datetime.fromisoformat(saved["as_of"]).date(),
                [r["summary"] for r in saved["risks"]]) == (
                health.project, health.status, health.score, now.date(), [s.summary for s in health.signals])
    except (ValueError, KeyError, TypeError):
        log.warning("%s is not a saved report", path)
        return None, "outdated"
    return (saved, "ready") if same else (None, "outdated")


def _link(url: str) -> str:
    """Only real web links. The sample data points at .example sites, which don't exist."""
    parts = urlsplit(url)
    return url if parts.scheme in ("http", "https") and not (parts.hostname or "").endswith(".example") else ""


def _explain(error: LLMError) -> str:
    """One readable line. The full error, which can be long, goes to the log."""
    text = str(error)
    if "429" in text:
        return ("The AI's usage limit was reached. Wait a minute and try again. "
                "If it keeps happening, the limit for the day may be used up.")
    return text if len(text) <= 300 else f"{text[:300]}…"


def create_app(snap: ProjectSnapshot, notes: list[Note], now: datetime, *, report_path: Path | None = None,
               make_llm: Callable[[], LLM], make_embedder: Callable[[], Embedder] | None = None,
               ready: Callable[[], bool] = model_ready, suggestions: list[str] | None = None,
               sample: bool = False) -> FastAPI:
    health = assess(snap, now=now)
    evidence = build_evidence(snap, notes, health)
    pieces: dict[str, list[Evidence]] = {}
    for e in evidence:
        pieces.setdefault(e.source, []).append(e)
    by_url = {e.url: e for e in reversed(evidence) if e.url and e.kind in ("item", "milestone")}
    keyword_index = Index(evidence)
    index: Index | None = None
    index_lock = Lock()

    def full_index() -> Index:
        """Built on the first question, then kept. Vectors come from the local cache when it has them."""
        nonlocal index
        with index_lock:
            if index is None:
                index = Index(evidence, make_embedder()) if make_embedder else keyword_index
            return index

    def reference(url: str) -> dict:
        e = by_url.get(url)
        return {"source": e.source if e else "", "title": e.title if e else url}

    def milestones() -> list[dict]:
        flags = {url: s.rule for s in health.signals if s.rule.startswith("milestone_") for url in s.evidence}
        dated = sorted(snap.milestones, key=lambda m: (m.due_on is None, m.due_on.timestamp() if m.due_on else 0))
        return [{"title": m.title, "source": f"milestone:{m.title}", "due_on": m.due_on.date().isoformat() if m.due_on else None,
                 "open": m.open_items, "closed": m.closed_items, "percent": m.percent_complete,
                 "flag": flags.get(m.url, "")} for m in dated]

    app = FastAPI(title="Program Health Copilot", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def browser_rules(request, call_next):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-cache"
        return response

    @app.get("/")
    def dashboard_page():
        return FileResponse(STATIC / "index.html")

    @app.get("/chat")
    def chat_page():
        return FileResponse(STATIC / "chat.html")

    @app.get("/api/project")
    def project():
        return {"project": health.project, "as_of": now.isoformat(), "sample": sample, "model_ready": ready(),
                "suggestions": suggestions or [], "max_question_chars": MAX_QUESTION_CHARS}

    @app.get("/api/dashboard")
    def dashboard():
        saved, state = load_saved_report(report_path, health, now)
        counts = Counter(s.severity for s in health.signals)
        return {
            "status": health.status, "score": health.score, "stats": health.stats,
            "deductions": [{"severity": s.value, "count": counts[s], "points": PENALTY[s]}
                           for s in (Severity.HIGH, Severity.MEDIUM, Severity.LOW) if counts[s]],
            "milestones": milestones(),
            "risks": [{**s.to_dict(), "evidence": [reference(url) for url in s.evidence]} for s in health.signals],
            "report_state": state, "report": saved,
        }

    @app.get("/api/source")
    def source(id: str):
        if id not in pieces:
            raise HTTPException(404, "That source is not part of this project.")
        found = pieces[id]
        return {"source": id, "kind": found[0].kind, "title": found[0].title, "link": _link(found[0].url),
                "pieces": [{"title": e.title, "text": e.text} for e in found]}

    @app.post("/api/ask")
    def ask(body: Question):
        question = body.question.strip()
        if not question:
            raise HTTPException(422, "Type a question first.")
        if not ready():
            # Without a key the search still works, so show what the model would have read.
            found = list({e.source: e for e in keyword_index.search(question)}.values())[:5]
            return {"question": question, "mode": "search",
                    "sources": [{"source": e.source, "title": e.title} for e in found]}
        try:
            result = qa.answer(question, full_index(), make_llm(), now)
        except LLMError as e:
            log.warning("Question failed: %s", e)
            raise HTTPException(502, _explain(e)) from e
        return {**result.to_dict(), "mode": "answer"}

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
