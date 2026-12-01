"""Deterministic risk rules and the program health score.

Design decision: rules DETECT risks, the LLM only EXPLAINS them (Weekend 2).
That keeps every flag explainable, testable and free to compute.

All thresholds live in Thresholds so they can be tuned per team and
reported in the eval results.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from copilot.models import ItemType, ProjectSnapshot, RiskSignal, Severity, WorkItem


@dataclass
class Thresholds:
    stale_pr_days: int = 7
    stale_pr_high_days: int = 21
    reopen_count: int = 1                 # reopened at least this many times
    owner_overload_items: int = 8         # open items assigned to one person
    blocker_unassigned_days: int = 2
    milestone_warn_days: int = 7          # due within N days and < warn_pct done
    milestone_warn_pct: float = 70.0


@dataclass
class HealthReport:
    project: str
    score: int                            # 0-100, higher is healthier
    status: str                           # "green" | "yellow" | "red"
    signals: list[RiskSignal] = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "project": self.project,
            "score": self.score,
            "status": self.status,
            "stats": self.stats,
            "signals": [s.to_dict() for s in self.signals],
        }


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _age_days(item: WorkItem, now: datetime) -> float:
    return (now - _utc(item.updated_at)).total_seconds() / 86400


# --- Rules ------------------------------------------------------------------

def stale_prs(snap: ProjectSnapshot, now: datetime, t: Thresholds) -> list[RiskSignal]:
    out = []
    for item in snap.items:
        if item.type is not ItemType.PULL_REQUEST or not item.is_open or item.is_draft:
            continue
        age = _age_days(item, now)
        if age >= t.stale_pr_days:
            sev = Severity.HIGH if age >= t.stale_pr_high_days else Severity.MEDIUM
            out.append(RiskSignal(
                rule="stale_pr",
                severity=sev,
                summary=f"PR '{item.title}' has had no activity for {int(age)} days",
                evidence=[item.url],
            ))
    return out


def reopened_issues(snap: ProjectSnapshot, now: datetime, t: Thresholds) -> list[RiskSignal]:
    out = []
    for item in snap.items:
        if item.type is ItemType.ISSUE and item.reopen_count >= t.reopen_count:
            sev = Severity.HIGH if item.reopen_count >= 2 else Severity.MEDIUM
            out.append(RiskSignal(
                rule="reopened_issue",
                severity=sev,
                summary=f"Issue '{item.title}' was reopened {item.reopen_count} time(s): possible quality gap",
                evidence=[item.url],
            ))
    return out


def owner_overload(snap: ProjectSnapshot, now: datetime, t: Thresholds) -> list[RiskSignal]:
    load = Counter(a for i in snap.items if i.is_open for a in i.assignees)
    out = []
    for owner, count in load.most_common():
        if count < t.owner_overload_items:
            break
        sev = Severity.HIGH if count >= 2 * t.owner_overload_items else Severity.MEDIUM
        evidence = [i.url for i in snap.items if i.is_open and owner in i.assignees][:10]
        out.append(RiskSignal(
            rule="owner_overload",
            severity=sev,
            summary=f"{owner} owns {count} open items (threshold {t.owner_overload_items})",
            evidence=evidence,
        ))
    return out


def unassigned_blockers(snap: ProjectSnapshot, now: datetime, t: Thresholds) -> list[RiskSignal]:
    out = []
    for item in snap.items:
        if item.is_open and item.is_blocker and not item.assignees:
            age = (now - _utc(item.created_at)).total_seconds() / 86400
            if age >= t.blocker_unassigned_days:
                out.append(RiskSignal(
                    rule="unassigned_blocker",
                    severity=Severity.HIGH,
                    summary=f"Blocker '{item.title}' has no owner after {int(age)} days",
                    evidence=[item.url],
                ))
    return out


def milestone_risk(snap: ProjectSnapshot, now: datetime, t: Thresholds) -> list[RiskSignal]:
    out = []
    for m in snap.milestones:
        if m.due_on is None or m.open_items == 0:
            continue
        due = _utc(m.due_on)
        if due < now:
            out.append(RiskSignal(
                rule="milestone_overdue",
                severity=Severity.HIGH,
                summary=f"Milestone '{m.title}' is {(now - due).days} days overdue "
                        f"with {m.open_items} open items ({m.percent_complete}% done)",
                evidence=[m.url] if m.url else [],
            ))
        elif due - now <= timedelta(days=t.milestone_warn_days) and m.percent_complete < t.milestone_warn_pct:
            out.append(RiskSignal(
                rule="milestone_at_risk",
                severity=Severity.MEDIUM,
                summary=f"Milestone '{m.title}' is due in {(due - now).days} days "
                        f"but only {m.percent_complete}% done",
                evidence=[m.url] if m.url else [],
            ))
    return out


RULES = [stale_prs, reopened_issues, owner_overload, unassigned_blockers, milestone_risk]

PENALTY = {Severity.LOW: 2, Severity.MEDIUM: 5, Severity.HIGH: 12}


def assess(
    snap: ProjectSnapshot,
    now: datetime | None = None,
    thresholds: Thresholds | None = None,
) -> HealthReport:
    """Run every rule and roll the results up into a 0-100 health score."""
    now = _utc(now) or datetime.now(timezone.utc)
    t = thresholds or Thresholds()

    signals: list[RiskSignal] = []
    for rule in RULES:
        signals.extend(rule(snap, now, t))

    order = {Severity.HIGH: 0, Severity.MEDIUM: 1, Severity.LOW: 2}
    signals.sort(key=lambda s: order[s.severity])

    score = max(0, 100 - sum(PENALTY[s.severity] for s in signals))
    high = sum(1 for s in signals if s.severity is Severity.HIGH)
    status = "red" if score < 60 or high >= 3 else "yellow" if score < 85 or high >= 1 else "green"

    open_items = [i for i in snap.items if i.is_open]
    stats = {
        "open_issues": sum(1 for i in open_items if i.type is ItemType.ISSUE),
        "open_prs": sum(1 for i in open_items if i.type is ItemType.PULL_REQUEST),
        "closed_last_7_days": sum(
            1 for i in snap.items
            if i.closed_at and now - _utc(i.closed_at) <= timedelta(days=7)
        ),
        "signals_by_severity": dict(Counter(s.severity.value for s in signals)),
    }
    return HealthReport(project=snap.name, score=score, status=status, signals=signals, stats=stats)
