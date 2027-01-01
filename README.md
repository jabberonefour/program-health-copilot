# Program Health Copilot

AI assistant that reads everything a program produces (GitHub issues and PRs, Jira exports, meeting notes) and tells you what's off-track and why, with citations.

> Status: **Weekend 3 of 4 in progress.** Ingest, the risk-signal engine, cited status reports and cited Q&A are built. Real Gemini runs on the sample data (December 30, 2026) covered 15 of 16 planted risks, then all 16 after a prompt fix. That fix was made on the same data, so it is not proof for other projects. Claude has not been run yet. The dashboard and chat pages run locally. The Cloud Run deploy comes next.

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

The same folder has issue comments (`github_threads.json`) and meeting notes (`notes/`), which `report` and `ask` read. `tests/fixtures/booking_app_answer_key.json` lists the planted risks and `booking_app_questions.json` has test questions. Both sit outside the folder so the copilot never reads its own answers.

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

## Status reports and Q&A

Both commands combine GitHub, Jira and meeting notes. `--dry-run` works without a Google account: `report` prints the exact prompt, and `ask` lists the sources it would read.

```bash
F=tests/fixtures/booking_app
SOURCES="--snapshot $F/github_snapshot.json --threads $F/github_threads.json --jira $F/jira_export.csv --base-url https://jira.example --notes $F/notes --now 2026-12-18T17:00:00+00:00"

python -m copilot.cli report $SOURCES --dry-run
python -m copilot.cli ask "Has the load test been done?" $SOURCES --dry-run

# These call a model, so they need a key (see Setup)
python -m copilot.cli report $SOURCES
python -m copilot.cli ask "Has the load test been done?" $SOURCES
python -m copilot.cli report $SOURCES --model claude   # Vertex AI only

# A live repo
python -m copilot.cli report --repo owner/repo --since 2026-12-01 --notes path/to/notes
```

(In zsh, the macOS default, write `${=SOURCES}` instead of `$SOURCES`.)

**How citations are checked.** The model must give a source and a word-for-word quote for every claim. Code then rejects a claim if the source wasn't in the prompt, the quote isn't in that source, a number in the claim isn't in a cited source, or the claim contains a link. The model gets one chance to fix what failed. Anything that still fails is left out, and the report says how many problems there were. This catches invented sources, quotes and figures. It does not prove that a real quote supports the claim. In one real run, a claim said the status was "reported as yellow to clinics" when the notes say it *will be*, and it passed. Catching that is what the weekend 4 judge is for.

**How search works.** `ask` merges keyword search (BM25) with `gemini-embedding-2` embeddings. Vectors are cached in `.copilot_cache/`. Add `--keyword-only` to skip embeddings.

## Dashboard and chat

```bash
python -m copilot.cli serve          # the invented booking-app project
```

Open http://localhost:8000. Press Control+C in Terminal to stop. Only your own computer can connect.

- **Dashboard:** status, score, milestones and flagged risks, straight from the rules. It never calls a model, so it opens right away.
- **Chat:** cited answers. Click a source number to see the quote highlighted in the original text. This needs a key (see Setup). Without one, it lists the closest sources instead. Each question is answered on its own, with no memory of the last one.

The written explanations on the dashboard come from a saved report, because writing one takes several minutes on a free key. The sample project comes with one that Gemini wrote on January 1, 2027. To write a new one:

```bash
python -m copilot.cli report --demo --save data/booking_app_report.json
```

A saved report is shown only if its project, date, score and flagged risks match the current data.

For your own project, name the sources the same way as for `report`, for example `serve --repo owner/repo --notes path/to/notes --report my_report.json`.

## Architecture

```
GitHub, Jira ─► Normalize (WorkItem, Milestone) ─► Signal engine (rules) ─► Status, score, flagged risks
                          │                                                          │
Meeting notes ────────────┴──────────────► Evidence pieces ◄─────────────────────────┘
                                                  │
                    report: everything that fits  │  ask: search (BM25 + embeddings)
                                                  ▼
                              Gemini, or Claude on Vertex AI ─► Citation check ─► Report or answer
```

**Key design decision:** deterministic rules *detect* risks; the LLM only *explains* them. Every flag is explainable, unit-tested and free to compute, and the LLM can't change the status, the score or the list of flagged risks.

Some risks only show up in conversation, such as a promise made on a call. The LLM may report those in a separate section, "Also found in notes and comments". Each one needs a checked quote, and none of them affect the score.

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

`report` and `ask` need one of these in `.env`:

- **`GEMINI_API_KEY` (free to start).** Create a key in [Google AI Studio](https://aistudio.google.com/apikey), in a project with no billing linked. Google uses free-tier prompts to improve its products, so use it only with the sample data or public repos.
- **`GOOGLE_CLOUD_PROJECT` (billed).** Enable the Vertex AI API and sign in with `gcloud auth application-default login`. `--model claude` needs this, plus Claude Haiku enabled in Model Garden. If your Google organization restricts partner model features, an admin may need to allow `structured_outputs`.

## Roadmap

- [x] Weekend 1: ingest (GitHub, Jira CSV), signal engine, tests, CI
- [ ] Weekend 2: Gemini (Vertex AI) report generation with citations; embeddings + RAG Q&A; Claude Haiku comparison (built and run with Gemini; Claude comparison still to run)
- [ ] Weekend 3: FastAPI + dashboard/chat frontend; Docker; deploy to Cloud Run with Cloud SQL (pgvector) (dashboard and chat built; Docker and deploy still to do)
- [ ] Weekend 4: eval harness (precision/recall, citation accuracy, cost per report), demo video

## Tech stack

Python 3.12+, requests, Vertex AI (Gemini 3.8 Flash, Gemini Embedding 2, Claude Haiku 5.5), FastAPI, plain HTML/CSS/JavaScript, pytest, GitHub Actions. Coming: Cloud SQL + pgvector, Cloud Run.
