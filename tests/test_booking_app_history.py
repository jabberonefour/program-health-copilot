"""The invented booking app history must trigger exactly the risks in its answer key."""

import json
from datetime import datetime
from pathlib import Path

import pytest

from copilot.cli import load_fixture
from copilot.ingest.jira_csv import load_jira_csv
from copilot.signals.rules import assess

FIXTURES = Path(__file__).parent / "fixtures"
HISTORY = FIXTURES / "booking_app"
KEY = json.loads((FIXTURES / "booking_app_answer_key.json").read_text())


def load(source):
    if source == "github":
        return load_fixture(str(HISTORY / "github_snapshot.json"))
    return load_jira_csv(HISTORY / "jira_export.csv", base_url=KEY["jira_base_url"])


@pytest.mark.parametrize("source", ["github", "jira"])
def test_engine_flags_exactly_the_planted_risks(source):
    report = assess(load(source), now=datetime.fromisoformat(KEY["now"]))
    found = sorted((s.rule, s.severity.value, s.evidence[0]) for s in report.signals)
    planted = sorted(
        (r["rule"], r["severity"], r["evidence"])
        for r in KEY["engine_should_flag"] if r["source"] == source
    )
    assert found == planted


def test_milestone_counts_match_items():
    snap = load("github")
    for m in snap.milestones:
        items = [i for i in snap.items if i.milestone == m.title]
        assert (m.open_items, m.closed_items) == (
            sum(i.is_open for i in items), sum(not i.is_open for i in items))


def test_answer_key_sources_exist():
    ids = {i.id for source in ("github", "jira") for i in load(source).items}
    for risk in KEY["only_in_text"]:
        for ref in risk["sources"]:
            assert ref in ids or (HISTORY / ref).is_file(), ref
