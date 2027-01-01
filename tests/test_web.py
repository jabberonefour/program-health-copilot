import json

import pytest
from fastapi.testclient import TestClient

from copilot import cli, qa
from copilot.evidence import build_evidence
from copilot.llm import LLMError
from copilot.report import write_report
from copilot.retrieval import Index
from copilot.signals.rules import assess
from copilot.web import demo
from copilot.web.app import create_app
from tests.test_ai import KEY, NOW, QUESTIONS, ScriptedLLM, claim, scripted_report, source_id


@pytest.fixture(scope="module")
def sources():
    args = cli.argparse.Namespace(repo=None, name=None, since=None)
    cli.use_demo(args)
    return cli.load_sources(args)


def client(sources, *answers, ready=True, **options):
    llm = ScriptedLLM(*answers)
    app = create_app(*sources, NOW, make_llm=lambda: llm, ready=lambda: ready, **options)
    return TestClient(app), llm


def saved_report(sources, path):
    snap, notes = sources
    health = assess(snap, now=NOW)
    evidence = build_evidence(snap, notes, health)
    report = write_report(health, evidence, ScriptedLLM(scripted_report(evidence, health)), NOW).to_dict()
    path.write_text(json.dumps(report))
    return report


@pytest.mark.parametrize("path", ["/", "/chat", "/static/app.css", "/static/common.js", "/static/dashboard.js",
                                  "/static/chat.js"])
def test_pages_load_and_only_run_our_own_scripts(sources, path):
    response = client(sources)[0].get(path)
    assert response.status_code == 200
    assert "default-src 'self'" in response.headers["content-security-policy"]


def test_dashboard_needs_no_model_and_shows_every_flagged_risk(sources):
    web, llm = client(sources, ready=False)
    data = web.get("/api/dashboard").json()
    assert (data["status"], data["score"], data["report_state"], data["report"]) == ("red", 15, "missing", None)
    assert 100 - sum(d["count"] * d["points"] for d in data["deductions"]) == data["score"]
    assert len(data["risks"]) == len(KEY["engine_should_flag"])
    assert {m["title"]: m["flag"] for m in data["milestones"]} == {
        "Booking core cleanup": "", "Reschedule and reminders": "milestone_overdue",
        "Pilot launch": "milestone_at_risk", "Payments and deposits": ""}
    assert llm.prompts == []


def test_every_source_on_the_dashboard_can_be_opened(sources, tmp_path):
    path = tmp_path / "r.json"
    saved_report(sources, path)
    web, _ = client(sources, report_path=path)
    data = web.get("/api/dashboard").json()
    assert data["report_state"] == "ready"
    refs = [r for s in data["risks"] for r in s["evidence"]] + data["milestones"]
    refs += [c for r in data["report"]["risks"] + data["report"]["text_risks"] for cl in r["claims"] for c in cl["citations"]]
    for ref in refs:
        assert web.get("/api/source", params={"id": ref["source"]}).status_code == 200, ref


@pytest.mark.parametrize("change", [{"score": 90}, {"as_of": "2026-12-01T00:00:00+00:00"}, {"risks": []}, None])
def test_a_report_about_other_data_is_not_shown(sources, tmp_path, change):
    path = tmp_path / "r.json"
    report = saved_report(sources, path)
    path.write_text(json.dumps({**report, **change}) if change else "[]")
    data = client(sources, report_path=path)[0].get("/api/dashboard").json()
    assert (data["report_state"], data["report"]) == ("outdated", None)


def test_the_committed_sample_report_matches_the_sample_data(sources):
    """If this fails, the sample data or a rule changed. Run `report --demo --save` again."""
    web, _ = client(sources, report_path=demo.REPORT)
    data = web.get("/api/dashboard").json()
    assert data["report_state"] == "ready"
    for c in [c for r in data["report"]["risks"] + data["report"]["text_risks"] for cl in r["claims"] for c in cl["citations"]]:
        source = web.get("/api/source", params={"id": c["source"]}).json()
        assert any(c["title"] == p["title"] and c["quote"] in p["text"] for p in source["pieces"]), c


def test_sources_show_their_text_and_no_dead_links(sources):
    web, _ = client(sources)
    note = web.get("/api/source", params={"id": "notes/2026-12-16-weekly-sync.md"}).json()
    assert any("Load test: not started" in p["text"] for p in note["pieces"])
    issue = web.get("/api/source", params={"id": "jira:BOOK-8"}).json()
    assert issue["link"] == ""               # jira.example doesn't exist
    assert web.get("/api/source", params={"id": "../.env"}).status_code == 404


def test_chat_returns_a_cited_answer(sources):
    snap, notes = sources
    question = "Can we send enough emails for the pilot?"
    index = Index(build_evidence(snap, notes, assess(snap, now=NOW)))
    sid = source_id(qa.retrieve(question, index), "jira:BOOK-8")
    web, _ = client(sources, {"answered": True, "claims": [
        claim("No. The pilot needs about 600 a day.", sid, "The pilot needs about 600.")]})
    data = web.post("/api/ask", json={"question": f"  {question} "}).json()
    assert (data["mode"], data["answered"]) == ("answer", True)
    assert data["claims"][0]["citations"][0]["source"] == "jira:BOOK-8"


def test_chat_without_a_key_lists_sources_and_calls_no_model(sources):
    web, llm = client(sources, ready=False)
    data = web.post("/api/ask", json={"question": QUESTIONS["answerable"][3]["question"]}).json()
    assert data["mode"] == "search" and 0 < len(data["sources"]) <= 5
    assert llm.prompts == []


def test_chat_problems_are_explained(sources):
    def broken():
        raise LLMError("The free limit was reached")
    web = TestClient(create_app(*sources, NOW, make_llm=broken, ready=lambda: True))
    response = web.post("/api/ask", json={"question": "Is it done?"})
    assert response.status_code == 502 and "free limit" in response.json()["detail"]
    assert web.post("/api/ask", json={"question": "  "}).status_code == 422
    assert web.post("/api/ask", json={"question": "x" * 501}).status_code == 422


def test_a_usage_limit_is_explained_in_plain_words(sources):
    def limited():
        raise LLMError("The call to gemini failed: 429 RESOURCE_EXHAUSTED {'error': {}}")
    web = TestClient(create_app(*sources, NOW, make_llm=limited, ready=lambda: True))
    detail = web.post("/api/ask", json={"question": "Is it done?"}).json()["detail"]
    assert "usage limit" in detail and "RESOURCE_EXHAUSTED" not in detail


def test_answer_key_is_not_reachable(sources):
    web, _ = client(sources)
    for path in ("/static/../../../tests/fixtures/booking_app_answer_key.json", "/static/%2e%2e/app.py"):
        assert web.get(path).status_code == 404


def test_report_save_and_serve_defaults(monkeypatch, tmp_path, capsys):

    def fake_llm(_):
        args = cli.argparse.Namespace(repo=None, name=None, since=None)
        cli.use_demo(args)
        snap, notes = cli.load_sources(args)
        health = assess(snap, now=NOW)
        return ScriptedLLM(scripted_report(build_evidence(snap, notes, health), health))
    monkeypatch.setattr("copilot.llm.make_llm", fake_llm)
    path = tmp_path / "new" / "r.json"
    assert cli.main(["report", "--demo", "--save", str(path)]) == 0
    assert json.loads(path.read_text())["score"] == 15
    capsys.readouterr()

    started = {}
    monkeypatch.setattr("uvicorn.run", lambda app, **options: started.update(options, app=app))
    assert cli.main(["serve", "--report", str(path)]) == 0
    assert started["host"] == "127.0.0.1"
    web = TestClient(started["app"])
    assert web.get("/api/project").json()["suggestions"] == demo.SUGGESTIONS
    assert web.get("/api/dashboard").json()["report_state"] == "ready"


def test_demo_cannot_be_mixed_with_other_sources():
    with pytest.raises(SystemExit):
        cli.main(["serve", "--demo", "--notes", "somewhere"])
