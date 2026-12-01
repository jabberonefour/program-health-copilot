from copilot.ingest.jira_csv import load_jira_csv

CSV = """Issue key,Summary,Status,Assignee,Priority,Labels,Created,Updated,Resolved,Sprint
PAY-1,Ledger migration,In Progress,Dana Lee,Highest,backend db,2026-11-01 09:00,2026-11-20 09:00,,Sprint 12
PAY-2,Update runbook,Done,Sam Ito,Low,docs,2026-11-02 09:00,2026-11-05 09:00,2026-11-05 09:00,Sprint 12
PAY-3,Vendor contract signed,To Do,Unassigned,Medium,,2026-11-03 09:00,2026-11-03 09:00,,
"""


def test_load_jira_csv(tmp_path):
    path = tmp_path / "export.csv"
    path.write_text(CSV)
    snap = load_jira_csv(path, base_url="https://acme.atlassian.net/")

    by_id = {i.id: i for i in snap.items}
    assert set(by_id) == {"jira:PAY-1", "jira:PAY-2", "jira:PAY-3"}

    pay1 = by_id["jira:PAY-1"]
    assert pay1.state == "open"
    assert pay1.is_blocker                       # "Highest" priority
    assert pay1.labels == ["backend", "db", "Highest"]
    assert pay1.milestone == "Sprint 12"
    assert pay1.url == "https://acme.atlassian.net/browse/PAY-1"

    assert by_id["jira:PAY-2"].state == "closed"
    assert by_id["jira:PAY-2"].closed_at is not None
    assert by_id["jira:PAY-3"].assignees == []   # "Unassigned" is not a person
