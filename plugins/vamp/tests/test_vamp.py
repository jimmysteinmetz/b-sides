"""Tests for `vamp`, the one command over the queue, park and bar tools."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import agent_queue, page, vamp
from tools import park as park_cli


def test_help_lists_every_verb_and_hides_the_plumbing() -> None:
    shown = CliRunner().invoke(vamp.cli, ["--help"]).output
    own = ["eod", "purge", "list", "morning", "brief", "park", "find"]
    for verb in own + [v for v, *_ in vamp.VERBS]:
        assert f"  {verb} " in shown, verb
    for verb, _, _ in vamp.PLUMBING:
        assert f"  {verb} " not in shown, verb
        assert verb in vamp.cli.commands  # still runs
    assert "  find " in CliRunner().invoke(park_cli.cli, ["--help"]).output  # alias untouched


@pytest.mark.parametrize("verb", ["park", "find"])
def test_claude_only_verbs_say_where_to_run_them(verb: str) -> None:
    result = CliRunner().invoke(vamp.cli, [verb, "#acme", "https://example.com/x"])
    assert result.exit_code == 1 and f"/vamp {verb}" in result.output


@pytest.mark.parametrize("verb, target", [("eod", "close_out"), ("purge --keys", "purge")])
def test_key_reading_verbs_refuse_without_a_terminal(
    verb: str, target: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agent_queue, target, lambda: pytest.fail("ran without a terminal"))
    result = CliRunner().invoke(vamp.cli, verb.split())
    assert result.exit_code == 1 and "cmux terminal" in result.output


def test_purge_opens_the_page_and_list_prints_when_piped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(page, "visit", lambda where="": f"Opened /{where}")
    monkeypatch.setattr(vamp.parked, "load", list)
    run = CliRunner()
    assert run.invoke(vamp.cli, ["purge"]).output == "Opened /#purge\n"  # from Claude too
    assert run.invoke(vamp.cli, ["list"]).output == "The park list is empty.\n"


def test_no_verb_prints_the_queue(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent_queue, "_load", list)
    monkeypatch.setattr(agent_queue, "_runway", lambda: None)
    monkeypatch.setattr(agent_queue, "_wakes", list)
    monkeypatch.setattr(agent_queue, "render", lambda *a, **k: "QUEUE")
    result = CliRunner().invoke(vamp.cli, [])
    assert result.exit_code == 0 and result.output.strip() == "QUEUE"
