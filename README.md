# Program Health Copilot

AI assistant that reads everything a program produces (GitHub issues and PRs, Jira exports, meeting notes) and tells you what's off-track and why, with citations.

> Status: **Weekend 1 of 4 complete.** Data ingest and the risk-signal engine are built and tested. Gemini-powered reports, RAG Q&A, the dashboard and the Cloud Run deploy come next.

## What works today

```bash
python -m copilot.cli github pallets/flask --since 2026-11-01
python -m copilot.cli jira my_export.csv --base-url https://yourco.atlassian.net
python -m copilot.cli fixture tests/fixtures/sample_snapshot.json --now 2026-11-30T12:00:00+00:00
```

There is also a larger sample: seven weeks of invented history for a team building a booking app. The people, clinics and links are all made up.

```bash
python -m copilot.cli fixture tests/fixtures/booking_app/github_snapshot.json --now 2026-12-18T17:00:00+00:00
python -m copilot.cli jira tests/fixtures/booking_app/jira_export.csv --base-url https://jira.example --now 2026-12-18T17:00:00+00:00
```

The same folder has issue comments (`github_threads.json`) and meeting notes (`notes/`), which nothing reads yet. `tests/fixtures/booking_app_answer_key.json` lists the planted risks. It sits outside the folder so the copilot never reads its own answers.

Sample output (demo fixture):

```
# Program health: demo/payments-service
**Status:** RED  |  **Score:** 32/100
- [HIGH] PR 'Add retry logic to settlement job' has had no activity for 28 days
- [HIGH] Blocker 'PCI audit log export missing fields' has no owner after 6 days
- [HIGH] Milestone 'Beta hardening' is 10 days overdue with 2 open items (83.3% done)
- [MEDIUM] alice owns 9 open items (threshold 8)
...
```

## Architecture

```
GitHub API ─┐
Jira CSV  ──┼─► Normalize (WorkItem, Milestone) ─► Signal engine (rules) ─► Health score + risks
Notes     ──┘                                         │
                                                      └─► [next] Gemini on Vertex AI writes the
                                                          report and explains each risk, with citations
```

**Key design decision:** deterministic rules *detect* risks; the LLM only *explains* them. Every flag is explainable, unit-tested and free to compute, and the LLM can't invent a risk that has no evidence.

## Risk rules

| Rule | Fires when | Severity |
| --- | --- | --- |
| `stale_pr` | Open, non-draft PR idle 7+ days | Medium; High at 21+ days |
| `reopened_issue` | Issue reopened 1+ times | Medium; High at 2+ |
| `owner_overload` | One person owns 8+ open items | Medium; High at 16+ |
| `unassigned_blocker` | Blocker/P0/critical with no owner for 2+ days | High |
| `milestone_overdue` | Past due with open items | High |
| `milestone_at_risk` | Due within 7 days and under 70% done | Medium |

Thresholds are tunable in `copilot/signals/rules.py` (`Thresholds`). Health score = 100 minus 12 per High and 5 per Medium; red under 60 or 3+ Highs, yellow under 85 or any High.

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # add GITHUB_TOKEN
pytest
```

## Roadmap

- [x] Weekend 1: ingest (GitHub, Jira CSV), signal engine, tests, CI
- [ ] Weekend 2: Gemini (Vertex AI) report generation with citations; embeddings + RAG Q&A; Claude Haiku comparison
- [ ] Weekend 3: FastAPI + dashboard/chat frontend; Docker; deploy to Cloud Run with Cloud SQL (pgvector)
- [ ] Weekend 4: eval harness (precision/recall, citation accuracy, cost per report), demo video

## Tech stack

Python 3.12+, requests, pytest, GitHub Actions. Coming: FastAPI, Vertex AI (Gemini Flash, Claude Haiku), Cloud SQL + pgvector, Cloud Run.
