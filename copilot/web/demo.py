"""The invented booking-app project, used by --demo and by `serve` when no source is named."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_DATA = ROOT / "tests" / "fixtures" / "booking_app"

SOURCES = {
    "snapshot": str(_DATA / "github_snapshot.json"),
    "threads": str(_DATA / "github_threads.json"),
    "jira": str(_DATA / "jira_export.csv"),
    "notes": str(_DATA / "notes"),
    "base_url": "https://jira.example",
    "now": "2026-12-18T17:00:00+00:00",
}
REPORT = ROOT / "data" / "booking_app_report.json"
SUGGESTIONS = [
    "Has the load test been done?",
    "Can we send enough emails for the pilot?",
    "Who can deploy to production while Callum is on leave?",
    "What is the budget for the pilot?",
]
