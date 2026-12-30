"""Reports and Q&A, with a scripted model in place of a real one.

These prove the plumbing and the citation checks. They say nothing about how
well Gemini or Claude writes.
"""

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from copilot import qa
from copilot.cli import load_fixture, main
from copilot.citations import Checker
from copilot.evidence import MAX_CHARS, Evidence, build_evidence
from copilot.ingest.github import GitHubClient, attach_comments
from copilot.ingest.jira_csv import load_jira_csv
from copilot.ingest.notes import attach_threads, load_notes
from copilot.llm import Claude, Gemini, GeminiEmbedder, LLMError, LLMResult
from copilot.models import ItemType, ProjectSnapshot, WorkItem
from copilot.report import render_report, select_evidence, write_report
from copilot.retrieval import Index
from copilot.signals.rules import assess

FIXTURES = Path(__file__).parent / "fixtures"
HISTORY = FIXTURES / "booking_app"
KEY = json.loads((FIXTURES / "booking_app_answer_key.json").read_text())
QUESTIONS = json.loads((FIXTURES / "booking_app_questions.json").read_text())
NOW = datetime.fromisoformat(KEY["now"])
SOURCES = [
    "--snapshot", str(HISTORY / "github_snapshot.json"), "--threads", str(HISTORY / "github_threads.json"),
    "--jira", str(HISTORY / "jira_export.csv"), "--base-url", KEY["jira_base_url"],
    "--notes", str(HISTORY / "notes"), "--now", KEY["now"],
]


class ScriptedLLM:
    model = "scripted"

    def __init__(self, *answers):
        self.answers, self.prompts = list(answers), []

    def generate(self, system, prompt, schema):
        self.prompts.append(prompt)
        return LLMResult(self.answers.pop(0), 100, 10)


@pytest.fixture(scope="module")
def project():
    github = load_fixture(str(HISTORY / "github_snapshot.json"))
    jira = load_jira_csv(HISTORY / "jira_export.csv", base_url=KEY["jira_base_url"])
    snap = ProjectSnapshot(github.name, github.items + jira.items, github.milestones)
    attach_threads(HISTORY / "github_threads.json", snap)
    health = assess(snap, now=NOW)
    return health, build_evidence(snap, load_notes(HISTORY / "notes"), health)


def claim(text, source, quote):
    return {"text": text, "citations": [{"source": source, "quote": quote}]}


def source_id(evidence, source, containing=""):
    """The S-number a source gets when this evidence list goes into a prompt."""
    return next(f"S{n}" for n, e in enumerate(evidence, 1) if e.source == source and containing in e.text)


# --- evidence -----------------------------------------------------------------

def test_merging_sources_keeps_exactly_the_planted_risks(project):
    health, _ = project
    assert sorted(s.evidence[0] for s in health.signals) == sorted(r["evidence"] for r in KEY["engine_should_flag"])


def test_every_source_behind_the_text_only_risks_reaches_the_report(project):
    health, evidence = project
    chosen, left_out = select_evidence(evidence, health)
    assert left_out == 0
    assert {ref for r in KEY["only_in_text"] for ref in r["sources"]} <= {e.source for e in chosen}


def test_answer_key_and_questions_never_reach_a_prompt(project):
    text = "\n".join(e.text for e in project[1])
    assert "Answer key" not in text and "Keep this file out" not in text
    assert not any(r["risk"] in text for r in KEY["only_in_text"])


def test_long_text_is_split_without_losing_any():
    words = " ".join(f"word{n}" for n in range(2000))
    item = WorkItem("github:a/b#1", "github", ItemType.ISSUE, "Long", "u", "open", NOW, NOW, body=words)
    snap = ProjectSnapshot("a/b", [item])
    pieces = [e.text for e in build_evidence(snap, [], assess(snap, now=NOW)) if e.kind == "item"]
    assert len(pieces) > 1 and all(len(p) < MAX_CHARS + 300 for p in pieces)
    assert " ".join(p.split("\n", 3)[3] for p in pieces) == words


def test_flagged_items_and_notes_come_first_when_space_is_short(project):
    health, evidence = project
    chosen, left_out = select_evidence(evidence, health, limit=15_000)
    assert left_out > 0
    assert {e.source for e in evidence if e.kind == "signal"} <= {e.source for e in chosen}
    flagged = {url for s in health.signals for url in s.evidence}
    assert all(e.url in flagged or e.kind != "item" for e in chosen)


def test_jira_comments_are_read(tmp_path):
    path = tmp_path / "j.csv"
    path.write_text("Issue key,Summary,Status,Created,Comment,Comment\n"
                    "A-1,T,To Do,2026-12-01,01/Dec/26 10:00 AM;user1;Waiting; on legal,odd text\n")
    comments = load_jira_csv(path).items[0].comments
    assert [(c.author, c.body) for c in comments] == [("user1", "Waiting; on legal"), ("", "odd text")]


def test_github_comments_are_attached_oldest_first():
    raw = [{"issue_url": "https://api.github.com/repos/a/b/issues/1", "user": {"login": who},
            "created_at": f"2026-12-0{day}T00:00:00Z", "body": who} for who, day in (("late", 2), ("early", 1))]
    raw.append({**raw[0], "issue_url": "https://api.github.com/repos/a/b/issues/99"})

    class Session:
        headers = {}

        def get(self, url, **_):
            assert url.endswith("/repos/a/b/issues/comments")
            return SimpleNamespace(json=lambda: raw, links={}, raise_for_status=lambda: None)

    item = WorkItem("github:a/b#1", "github", ItemType.ISSUE, "T", "u", "open", NOW, NOW)
    attach_comments(GitHubClient(session=Session()), "a/b", [item])
    assert [c.author for c in item.comments] == ["early", "late"]


# --- search ---------------------------------------------------------------------

def test_keyword_search_finds_a_source_for_every_question(project):
    index = Index(project[1])
    hits = total = 0
    for q in QUESTIONS["answerable"]:
        found = {e.source for e in index.search(q["question"])} & set(q["sources"])
        assert found, q["question"]
        hits, total = hits + len(found), total + len(q["sources"])
    assert hits / total >= 0.85


def test_embeddings_find_text_with_no_shared_words_and_are_cached(tmp_path):
    evidence = [Evidence("a", "note", "A", "", "The clinic is shut"), Evidence("b", "note", "B", "", "Invoices")]

    class Embedder:
        name, calls = "fake", 0

        def embed_documents(self, docs):
            self.calls += len(docs)
            return [[1.0, 0.0] if "shut" in d.text else [0.0, 1.0] for d in docs]

        def embed_query(self, question):
            return [0.9, 0.1]

    embedder, cache = Embedder(), tmp_path / "c.json"
    for _ in range(2):
        assert Index(evidence, embedder, cache).search("closed premises", k=1)[0].source == "a"
    assert embedder.calls == 2
    assert Index(evidence).search("closed premises") == []


# --- citation checks --------------------------------------------------------------

@pytest.mark.parametrize("raw, problem", [
    ({"text": "It is late.", "citations": []}, "no citation"),
    (claim("It is late.", "S9", "the form is not sent"), "does not exist"),
    (claim("It is late.", "S1", "the form was sent on Monday"), "is not in S1"),
    (claim("It is late.", "S1", "form"), "is not in S1"),
    (claim("The plan allows 250 a day.", "S1", "It allows 200 emails a day"), "250"),
    (claim("See https://evil.example", "S1", "It allows 200 emails a day"), "link"),
])
def test_unsupported_claims_are_rejected(raw, problem):
    checker = Checker({"S1": Evidence("n", "note", "Note", "", "It allows 200 emails a day. The form is not sent.")})
    assert checker.claims([raw]) == []
    assert problem in checker.problems[0]


def test_quotes_match_across_line_breaks_and_quote_styles():
    checker = Checker({"S1": Evidence("n", "note", "Note", "", "Due 2026-12-08.\nTobias: it\u2019s  next\non my list")})
    assert checker.claims([claim("Due December 8.", "S1", "it's next on my list")])
    assert checker.problems == []


# --- report -------------------------------------------------------------------------

def scripted_report(evidence, health):
    chosen, _ = select_evidence(evidence, health)
    limit = claim("The pilot needs about 600 emails a day but the plan allows 200.",
                  source_id(chosen, "jira:BOOK-8"), "Our plan allows 200 emails a day.")
    return {
        "summary": [claim("The score is 15 out of 100.", source_id(chosen, "overview"), "Health score: 15 out of 100")],
        "risks": [{"signal": source_id(chosen, f"signal:{n}"),
                   "claims": [claim(f"Explained {s.rule.replace('_', ' ')}.", source_id(chosen, f"signal:{n}"), s.summary)],
                   "next_step": "Agree an owner."} for n, s in enumerate(health.signals, 1)],
        "text_risks": [{"title": "Email limit is too low", "claims": [limit], "next_step": "Send the form."}],
    }


def test_report_shows_every_flagged_risk_and_keeps_text_risks_apart(project):
    health, evidence = project
    llm = ScriptedLLM(scripted_report(evidence, health))
    report = write_report(health, evidence, llm, NOW)
    text = render_report(report)
    assert report.dropped == [] and len(llm.prompts) == 1
    assert "**RED**  |  Score 15/100" in text
    assert all(s.summary in text for s in health.signals)
    flagged, found = text.split("## Also found in notes and comments (1)")
    assert "Email limit is too low" in found and "Email limit is too low" not in flagged
    assert "https://jira.example/browse/BOOK-8" in found
    assert json.loads(json.dumps(report.to_dict()))["score"] == 15


def test_bad_claims_get_one_retry_then_are_dropped(project):
    health, evidence = project
    bad = scripted_report(evidence, health)
    bad["risks"][0]["claims"] = [claim("Invented.", "S1", "words that are not in the source")]
    bad["risks"].pop()
    llm = ScriptedLLM(bad, bad)
    report = write_report(health, evidence, llm, NOW)
    text = render_report(report)
    assert len(llm.prompts) == 2 and "words that are not in the source" in llm.prompts[1]
    assert "Invented." not in text
    assert health.signals[0].summary in text and health.signals[-1].summary in text
    assert "2 problem(s) failed the citation check" in text
    assert report.usage.input_tokens == 200


# --- questions ------------------------------------------------------------------------

def test_answer_cites_its_source(project):
    index = Index(project[1])
    question = "Can we send enough emails for the pilot?"
    sid = source_id(qa.retrieve(question, index), "jira:BOOK-8")
    llm = ScriptedLLM({"answered": True, "claims": [
        claim("No. The plan allows 200 a day and the pilot needs about 600.", sid, "The pilot needs about 600.")]})
    text = qa.render_answer(qa.answer(question, index, llm, NOW))
    assert text.startswith("No. The plan allows 200 a day and the pilot needs about 600. [1]")
    assert "https://jira.example/browse/BOOK-8" in text


@pytest.mark.parametrize("reply", [
    {"answered": False, "claims": []},
    {"answered": True, "claims": [claim("The budget is $90,000.", "S1", "a made up quote here")]},
])
def test_no_supported_answer_says_so(project, reply):
    llm = ScriptedLLM(reply, reply)
    result = qa.answer(QUESTIONS["unanswerable"][0], Index(project[1]), llm, NOW)
    assert not result.answered
    assert qa.render_answer(result).startswith(qa.NOT_FOUND)


# --- model adapters ---------------------------------------------------------------------

def gemini_client(text, reason="STOP"):
    response = SimpleNamespace(text=text, candidates=[SimpleNamespace(finish_reason=reason)],
                               usage_metadata=SimpleNamespace(prompt_token_count=5, candidates_token_count=2,
                                                              thoughts_token_count=None))
    return SimpleNamespace(models=SimpleNamespace(generate_content=lambda **_: response))


def claude_client(text, reason="end_turn"):
    response = SimpleNamespace(stop_reason=reason, usage=SimpleNamespace(input_tokens=5, output_tokens=2),
                               content=[SimpleNamespace(type="thinking"), SimpleNamespace(type="text", text=text)])
    return SimpleNamespace(messages=SimpleNamespace(create=lambda **_: response))


@pytest.mark.parametrize("adapter, client, cut_off", [
    (Gemini, gemini_client, "MAX_TOKENS"), (Claude, claude_client, "refusal")])
def test_adapters_return_json_or_a_clear_error(adapter, client, cut_off):
    assert adapter(client=client('{"a": 1}')).generate("s", "p", {}) == LLMResult({"a": 1}, 5, 2)
    with pytest.raises(LLMError, match=cut_off):
        adapter(client=client('{"a": 1}', cut_off)).generate("s", "p", {})
    with pytest.raises(LLMError, match="valid JSON"):
        adapter(client=client("not json")).generate("s", "p", {})


def test_each_text_is_embedded_on_its_own():
    def embed_content(model, contents, config):
        return SimpleNamespace(embeddings=[SimpleNamespace(values=[1.0]) for _ in contents])
    embedder = GeminiEmbedder(client=SimpleNamespace(models=SimpleNamespace(embed_content=embed_content)))
    assert len(embedder.embed_documents([Evidence("a", "note", "A", "", "x")] * 120)) == 120


# --- command line -------------------------------------------------------------------------

def test_dry_runs_need_no_credentials(capsys, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "")
    assert main(["report", *SOURCES, "--dry-run"]) == 0
    assert "Today is Friday, December 18, 2026." in capsys.readouterr().out
    assert main(["ask", "Is the load test done?", *SOURCES, "--dry-run"]) == 0
    assert "Weekly sync" in capsys.readouterr().out


def test_missing_setup_is_explained(capsys, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "")
    assert main(["report", *SOURCES]) == 1
    assert "GEMINI_API_KEY" in capsys.readouterr().err
    assert main(["report", *SOURCES, "--model", "claude"]) == 1
    assert "GOOGLE_CLOUD_PROJECT is not set" in capsys.readouterr().err


def test_api_key_is_used_even_when_a_cloud_project_is_set(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "p")
    assert Gemini().client.vertexai is False
