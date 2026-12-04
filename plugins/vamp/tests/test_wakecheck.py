from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from click.testing import CliRunner

from lib import park, wakecheck
from tools import park as park_cli

EST = timezone(timedelta(hours=-5))
THU = datetime(2026, 1, 8, 9, 30, tzinfo=EST)


def _at(hour: int, minute: int = 0, day: datetime = THU) -> datetime:
    return day.replace(hour=hour, minute=minute)


def test_checks_run_weekdays_seven_to_seven_with_opus_at_its_hours() -> None:
    yesterday = _at(19) - timedelta(days=1)
    assert wakecheck.due_model(_at(6, 45), yesterday) is None
    assert wakecheck.due_model(_at(7), yesterday) == "opus"
    assert wakecheck.due_model(_at(7, 15), _at(7)) == "haiku"
    assert wakecheck.due_model(_at(11, 45), _at(7)) == "haiku"
    assert wakecheck.due_model(_at(12), _at(7)) == "opus"
    assert wakecheck.due_model(_at(8, 40), yesterday) == "opus"  # asleep at 7:00
    assert wakecheck.due_model(_at(19, 5), _at(12)) == "opus"
    assert wakecheck.due_model(_at(19, 15), _at(12)) is None
    assert wakecheck.due_model(_at(9, day=THU + timedelta(days=2)), yesterday) is None  # Saturday


def test_last_opus_skips_failed_runs(tmp_path: Path) -> None:
    log = tmp_path / "checks.jsonl"
    assert wakecheck.last_opus(log) is None
    for entry in (
        {"at": "2026-01-08T07:00:00-05:00", "model": "opus"},
        {"at": "2026-01-08T07:15:00-05:00", "model": "haiku"},
        {"at": "2026-01-08T12:00:00-05:00", "model": "opus", "error": "timed out"},
    ):
        wakecheck.record(entry, log)
    assert wakecheck.last_opus(log) == _at(7)


def _item(folder: Path, name: str, **extra: object) -> dict:
    item = {
        "id": name,
        "kind": "session",
        "session": f"s-{name}",
        "tier": "week",
        "line": "toy line",
        "wake": "Toy Person replies with the numbers",
        "threads": ["gmail:t1", "jira:TOY-1", "pr:https://git.example/pr/1"],
        "created": "2026-01-02T10:00:00-05:00",
        **extra,
    }
    park.save(item, folder)
    return item


def test_only_threads_a_connector_reads_are_watched_and_asked_about() -> None:
    link = (
        "slack:https://toy.slack.com/archives/C01TOY/p1700000000123456?thread_ts=1699999999.000100"
    )
    items = [
        {"id": "a", "line": "x", "tier": "week", "created": "c", "threads": ["pr:u", link]},
        {"id": "b", "kind": "task", "line": "y", "tier": "week", "created": "c"},
    ]
    assert [i["id"] for i in wakecheck.watched(items)] == ["a"]
    text = wakecheck.prompt(items, full=False, outcomes=[])
    asked = json.loads(text[text.index("Items:\n") + 7 :])
    assert [t["ref"] for t in asked[0]["threads"]] == [link]
    assert "channel_id=C01TOY message_ts=1699999999.000100" in asked[0]["threads"][0]["read"]
    assert "brief" not in asked[0] and "- none yet" in text


def test_news_wakes_once_and_the_same_message_reworded_does_not(tmp_path: Path) -> None:
    item = _item(tmp_path, "zeller", seen={"gmail:t1": "m1", "jira:TOY-1": "Open/2"})
    answer = {
        "items": [
            {
                "id": "zeller",
                "seen": {"gmail:t1": "m2", "jira:TOY-1": "Open/2", "gmail:other": "x"},
                "wake": {"trigger": "reply", "why": "Toy sent the numbers", "thread": "gmail:t1"},
                "tier": {"tier": "soon", "fact": "ignored outside the full review"},
            },
            {"id": "nobody", "seen": {}},
        ],
        "unreadable": [],
    }
    changes = wakecheck.decide([item], answer, full=False, log=tmp_path / "log")
    assert changes == [
        {
            "id": "zeller",
            "seen": {"gmail:t1": "m2"},
            "wake": {
                "trigger": "reply",
                "why": "Toy sent the numbers",
                "from": None,
                "thread": "gmail:t1",
                "mark": "m2",
            },
        }
    ]
    assert wakecheck.apply(changes, THU, tmp_path) == ["zeller: woke (reply) Toy sent the numbers"]
    saved = park.find("zeller", tmp_path)
    assert saved["seen"] == {"gmail:t1": "m2", "jira:TOY-1": "Open/2"}
    assert saved["woke"]["mark"] == "m2"

    # Fifteen minutes later Haiku words the same message differently: no new wake.
    answer["items"][0]["wake"]["why"] = "Numbers arrived from Toy"
    assert wakecheck.decide([saved], answer, full=False, log=tmp_path / "log") == []


def test_the_full_review_raises_an_fyi_but_not_a_message_he_dealt_with(tmp_path: Path) -> None:
    log = tmp_path / "wakes.jsonl"
    item = _item(tmp_path, "brunk", seen={"gmail:t1": "m2"})
    park.wake(item, "fyi", "Toy cc'd him", THU, None, "gmail:t1", tmp_path, "m2")
    item = park.find("brunk", tmp_path)
    raise_it = {
        "items": [
            {
                "id": "brunk",
                "seen": {"gmail:t1": "m2"},
                "wake": {
                    "trigger": "only-you",
                    "why": "Toy needs his sign-off",
                    "thread": "gmail:t1",
                },
                "tier": {"tier": "soon"},  # soon without its fact is not taken
            }
        ]
    }
    assert wakecheck.decide([item], raise_it, full=False, log=log) == []
    [change] = wakecheck.decide([item], raise_it, full=True, log=log)
    assert change["wake"]["trigger"] == "only-you" and "tier" not in change

    park.clear_wake(item, "dismissed", THU, tmp_path, log)
    item = park.find("brunk", tmp_path)
    assert wakecheck.decide([item], raise_it, full=True, log=log) == []


def test_tiers_change_only_in_the_full_review_and_over_a_fresh_read(tmp_path: Path) -> None:
    item = _item(tmp_path, "dees")
    answer = {"items": [{"id": "dees", "seen": {}, "tier": {"tier": "soon", "fact": "Due Fri"}}]}
    changes = wakecheck.decide([item], answer, full=True)
    park.save(park.find("dees", tmp_path) | {"purges": 2}, tmp_path)  # a purge meanwhile
    assert wakecheck.apply(changes, THU, tmp_path) == ["dees: week -> soon (Due Fri)"]
    saved = park.find("dees", tmp_path)
    assert (saved["tier"], saved["fact"], saved["purges"]) == ("soon", "Due Fri", 2)


def test_park_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder, log = tmp_path / "park", tmp_path / "checks.jsonl"
    folder.mkdir()
    _item(folder, "zeller")
    load, find, save = park.load, park.find, park.save
    monkeypatch.setattr(park, "load", lambda *_: load(folder))
    monkeypatch.setattr(park, "save", lambda item, *_: save(item, folder))
    monkeypatch.setattr(park, "FOLDER", folder)
    monkeypatch.setattr(wakecheck, "CHECKS_LOG", log)
    monkeypatch.setattr(wakecheck, "recent_outcomes", list)
    asked: list[tuple[str, str]] = []
    answer = {
        "items": [
            {
                "id": "zeller",
                "seen": {"gmail:t1": "m1"},
                "wake": {"trigger": "fyi", "why": "Toy replied-all", "thread": "gmail:t1"},
            }
        ],
        "unreadable": ["jira:TOY-1"],
    }

    def run(text: str, model: str) -> dict:
        asked.append((text, model))
        return {"structured_output": answer, "total_cost_usd": 0.01}

    monkeypatch.setattr(wakecheck, "run", run)
    runner = CliRunner()

    dry = runner.invoke(park_cli.cli, ["check", "--model", "haiku", "--dry-run"])
    assert dry.exit_code == 0 and "would change zeller" in dry.output
    assert "woke" not in find("zeller", folder) and not log.exists()

    ran = runner.invoke(park_cli.cli, ["check", "--model", "opus"])
    assert ran.exit_code == 0, ran.output
    assert ran.output.splitlines() == [
        "zeller: woke (fyi) Toy replied-all",
        "Could not read jira:TOY-1",
        "opus check of 1 items, $0.010.",
    ]
    assert [m for _, m in asked] == ["haiku", "opus"] and '"brief"' in asked[1][0]
    entry = json.loads(log.read_text())
    assert (entry["model"], entry["unreadable"], entry["cost_usd"]) == (
        "opus",
        ["jira:TOY-1"],
        0.01,
    )

    # Outside its hours, and with nothing watched, it does not run at all.
    monkeypatch.setattr(wakecheck, "due_model", lambda *_: None)
    assert runner.invoke(park_cli.cli, ["check"]).output == ""
    monkeypatch.setattr(wakecheck, "due_model", lambda *_: "haiku")
    (folder / "zeller.json").unlink()
    assert runner.invoke(park_cli.cli, ["check"]).output == "" and len(asked) == 2


def test_a_failed_check_is_logged_and_said(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _item(tmp_path, "zeller")
    load = park.load
    monkeypatch.setattr(park, "load", lambda *_: load(tmp_path))
    monkeypatch.setattr(wakecheck, "CHECKS_LOG", tmp_path / "checks.jsonl")

    def fail(*_: object) -> dict:
        raise wakecheck.CheckError("budget spent")

    monkeypatch.setattr(wakecheck, "run", fail)
    result = CliRunner().invoke(park_cli.cli, ["check", "--model", "haiku"])
    assert result.exit_code == 1 and "budget spent" in result.output
    assert json.loads((tmp_path / "checks.jsonl").read_text())["error"] == "budget spent"


def test_a_run_that_read_nothing_goes_once_more(monkeypatch: pytest.MonkeyPatch) -> None:
    blind = {"items": [{"id": "a", "seen": {}}], "unreadable": []}
    read = {"items": [{"id": "a", "seen": {"gmail:t1": "m1"}}], "unreadable": []}
    answers = iter([blind, read, blind, blind])
    monkeypatch.setattr(
        wakecheck,
        "_run_once",
        lambda *_: {"structured_output": next(answers), "total_cost_usd": 0.001},
    )
    out = wakecheck.run("x", "haiku")
    assert out["structured_output"] == read and out["total_cost_usd"] == 0.002
    with pytest.raises(wakecheck.CheckError, match="read no thread"):
        wakecheck.run("x", "haiku")
