"""Tests for the end-of-day close-out file. All data is invented."""

from __future__ import annotations

import json
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import closeout
from lib.handoff import Card

NOW = datetime(2026, 1, 5, 17, 30, tzinfo=UTC)


def _card(minutes_ago: int, **fields: object) -> Card:
    return Card(
        title="toy api",
        state="done",
        since=NOW - timedelta(minutes=minutes_ago),
        workspace_ref="",
        surface_ref="",
        session_id="s1",
        **fields,
    )


def test_suggest_keeps_last_answer_until_the_session_moves() -> None:
    card = _card(60, needs="review only")
    earlier = NOW - timedelta(minutes=30)
    assert closeout.suggest(card, {"next": "ship it", "finished": False}, earlier) == "ship it"
    assert closeout.suggest(card, {"next": None, "finished": True}, earlier) == "d"
    # The session finished another turn after the last close-out: its new block wins.
    later_card = _card(10, needs="review only")
    assert closeout.suggest(later_card, {"next": "ship it"}, earlier) == "review only"
    assert closeout.suggest(card, None, None) == "review only"
    assert closeout.suggest(_card(10), None, None) == ""


def test_entry_reads_d_as_finished_and_blank_as_no_step() -> None:
    card = _card(5, goal="build the toy", client="acme", due=date(2026, 1, 9))
    assert closeout.entry(card, " D ") == {
        "session": "s1",
        "title": "toy api",
        "client": "acme",
        "goal": "build the toy",
        "due": "2026-01-09",
        "finished": True,
        "parked": None,
        "next": None,
    }
    assert closeout.entry(card, " answer the toy question ")["next"] == "answer the toy question"
    assert closeout.entry(card, "")["next"] is None
    # A park has no next step; its name arrives once the park succeeds.
    parking = closeout.entry(card, "p #toy")
    assert (parking["finished"], parking["parked"], parking["next"]) == (False, None, None)


@pytest.mark.parametrize(
    ("answer", "tags"),
    [
        ("p", []),
        (" P #verizon  #toy ", ["#verizon", "#toy"]),
        ("ping the toy team", None),
        ("p review the toy PR", None),  # only #tags may follow, so this is a next step
        ("d", None),
        ("", None),
    ],
)
def test_park_tags(answer: str, tags: list[str] | None) -> None:
    assert closeout.park_tags(answer) == tags


def test_save_closes_the_day_and_becomes_the_next_previous(tmp_path: Path) -> None:
    assert not closeout.closed(NOW.date(), tmp_path)
    assert closeout.previous(tmp_path) == (None, {})
    path = closeout.save([closeout.entry(_card(5), "ship it")], NOW, tmp_path)
    assert path == tmp_path / "2026-01-05.json"
    assert closeout.closed(NOW.date(), tmp_path)
    assert not closeout.closed(date(2026, 1, 6), tmp_path)
    at, entries = closeout.previous(tmp_path)
    assert at == NOW and entries["s1"]["next"] == "ship it"


def test_previous_reads_the_newest_file_and_shrugs_at_a_broken_one(tmp_path: Path) -> None:
    closeout.save([closeout.entry(_card(5), "old")], NOW - timedelta(days=1), tmp_path)
    closeout.save([closeout.entry(_card(5), "new")], NOW, tmp_path)
    assert closeout.previous(tmp_path)[1]["s1"]["next"] == "new"
    (tmp_path / "2026-01-06.json").write_text(json.dumps({"date": "2026-01-06"}))
    assert closeout.previous(tmp_path) == (None, {})
