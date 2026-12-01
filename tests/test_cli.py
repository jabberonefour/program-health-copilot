import json
from pathlib import Path

from copilot.cli import main

FIXTURE = str(Path(__file__).parent / "fixtures" / "sample_snapshot.json")


def test_cli_markdown(capsys):
    assert main(["fixture", FIXTURE, "--now", "2026-11-30T12:00:00+00:00"]) == 0
    out = capsys.readouterr().out
    assert "# Program health: demo/payments-service" in out
    assert "**Status:** RED" in out


def test_cli_json(capsys):
    main(["fixture", FIXTURE, "--json", "--now", "2026-11-30T12:00:00+00:00"])
    data = json.loads(capsys.readouterr().out)
    assert data["score"] == 32
    assert len(data["signals"]) == 8
