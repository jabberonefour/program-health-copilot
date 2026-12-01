from datetime import datetime, timezone
from pathlib import Path

import pytest

from copilot.cli import load_fixture
from copilot.models import Severity
from copilot.signals.rules import Thresholds, assess

FIXTURE = Path(__file__).parent / "fixtures" / "sample_snapshot.json"
NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def report():
    return assess(load_fixture(FIXTURE), now=NOW)


def rules_fired(report, rule):
    return [s for s in report.signals if s.rule == rule]


def test_stale_prs_skip_drafts_and_recent(report):
    stale = rules_fired(report, "stale_pr")
    urls = {s.evidence[0] for s in stale}
    assert urls == {
        "https://github.com/demo/payments-service/pull/101",
        "https://github.com/demo/payments-service/pull/102",
    }
    sev = {s.evidence[0].rsplit("/", 1)[1]: s.severity for s in stale}
    assert sev["101"] is Severity.HIGH      # 28 days idle
    assert sev["102"] is Severity.MEDIUM    # 10 days idle


def test_reopened_issues_scale_severity(report):
    reopened = {s.evidence[0].rsplit("/", 1)[1]: s.severity for s in rules_fired(report, "reopened_issue")}
    assert reopened == {"201": Severity.HIGH, "203": Severity.MEDIUM}


def test_owner_overload_flags_alice_only(report):
    overload = rules_fired(report, "owner_overload")
    assert len(overload) == 1
    assert overload[0].summary.startswith("alice owns 9 open items")


def test_unassigned_blocker(report):
    blockers = rules_fired(report, "unassigned_blocker")
    assert [s.evidence[0] for s in blockers] == ["https://github.com/demo/payments-service/issues/202"]
    assert blockers[0].severity is Severity.HIGH


def test_milestones_overdue_and_at_risk(report):
    assert len(rules_fired(report, "milestone_overdue")) == 1
    assert "Beta hardening" in rules_fired(report, "milestone_overdue")[0].summary
    assert len(rules_fired(report, "milestone_at_risk")) == 1
    assert "v2.0 GA" in rules_fired(report, "milestone_at_risk")[0].summary


def test_score_and_status(report):
    # 4 HIGH x 12 + 4 MEDIUM x 5 = 68 penalty
    assert report.score == 32
    assert report.status == "red"
    assert report.signals[0].severity is Severity.HIGH   # sorted worst first


def test_every_signal_has_evidence(report):
    assert all(s.evidence for s in report.signals)


def test_thresholds_are_tunable():
    snap = load_fixture(FIXTURE)
    relaxed = Thresholds(stale_pr_days=30, owner_overload_items=20, reopen_count=5)
    report = assess(snap, now=NOW, thresholds=relaxed)
    assert not rules_fired(report, "stale_pr")
    assert not rules_fired(report, "owner_overload")
    assert not rules_fired(report, "reopened_issue")


def test_empty_project_is_green():
    from copilot.models import ProjectSnapshot
    report = assess(ProjectSnapshot(name="empty", items=[]), now=NOW)
    assert (report.score, report.status, report.signals) == (100, "green", [])
