"""The Bar's buttons and wheel, as the daemon reads them. No countdown or Shortcut ever runs."""

from __future__ import annotations

import sys
from datetime import UTC, datetime
from pathlib import Path

import click
import pytest
from busylib.features.input_events import ButtonEvent, EncoderEvent, SelectorEvent

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import bar as bar_tool
from tools.bar import VIEW_S, Dial, apply_input, view_frame

START, OK, BACK = (ButtonEvent(b, "press") for b in ("start", "ok", "back"))
TURN, BACK_TURN = EncoderEvent(1), EncoderEvent(-1)


@pytest.fixture
def actions(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    done: list[str] = []
    monkeypatch.setattr(bar_tool, "start_countdown", lambda kind, m: done.append(f"{kind} {m}"))
    monkeypatch.setattr(bar_tool.countdown, "finish", lambda *a, **k: done.append("cancel"))
    return done


def test_the_wheel_steps_through_the_views_both_ways_and_wraps() -> None:
    dial, seen = Dial(), []
    for event in [TURN] * 5 + [BACK_TURN] * 2:
        assert not apply_input(event, dial, 0.0)  # a turn redraws, nothing to read again
        seen.append(dial.view)
    assert seen == ["CALLS", "FOCUS", "DAY", "QUEUE", "CALLS", "QUEUE", "DAY"]


def test_a_wheel_view_goes_back_to_the_queue_fifteen_seconds_after_the_last_turn() -> None:
    dial = Dial()
    apply_input(TURN, dial, 100.0)
    apply_input(TURN, dial, 110.0)
    assert dial.shown(110.0 + VIEW_S - 1) == "FOCUS"
    assert dial.shown(110.0 + VIEW_S) == "QUEUE"


def test_start_sweeps_a_wheel_press_focuses_and_back_cancels(actions: list[str]) -> None:
    dial = Dial(view="DAY", until=1e9)
    assert all(apply_input(e, dial, 0.0) for e in (START, OK, BACK))
    assert actions == ["SWEEP 20", "FOCUS 60", "cancel"]
    assert dial.view == "QUEUE"  # a press always lands back on the queue


def test_back_in_a_call_ends_it_early_unless_it_cancels_a_countdown(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    left = tmp_path / "left-call.json"
    monkeypatch.setattr(bar_tool, "LEFT_CALL_FILE", left)
    monkeypatch.setattr(bar_tool.countdown, "finish", lambda *a, **k: "a sweep")
    assert apply_input(BACK, Dial(), 0.0, in_call=True)
    assert not left.exists()  # one press, one meaning: the countdown went
    monkeypatch.setattr(bar_tool.countdown, "finish", lambda *a, **k: None)
    apply_input(BACK, Dial(), 0.0)
    assert not left.exists()  # not in a call: nothing to end
    assert apply_input(BACK, Dial(), 0.0, in_call=True)
    assert bar_tool.load_left_call() is not None


def test_only_the_press_counts_not_the_release(actions: list[str]) -> None:
    assert not apply_input(ButtonEvent("start", "release"), Dial(), 0.0)
    assert actions == []


def test_outside_custom_the_controls_belong_to_the_bar(actions: list[str]) -> None:
    dial = Dial()  # the switch is taken to be on CUSTOM until it moves
    assert not apply_input(SelectorEvent("busy"), dial, 0.0)
    assert not any(apply_input(e, dial, 0.0) for e in (START, OK, BACK, TURN))
    assert actions == [] and dial.view == "QUEUE"
    assert apply_input(SelectorEvent("custom"), dial, 0.0)  # back on CUSTOM: redraw at once
    apply_input(START, dial, 0.0)
    assert actions == ["SWEEP 20"]


def test_calendar_views_show_a_question_mark_when_the_calendar_is_unreadable() -> None:
    def broken(now: datetime) -> list[dict]:
        raise RuntimeError("offline")

    now = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
    for view in ("CALLS", "DAY"):
        assert "O" in {k for row in view_frame(view, now, broken).px for k in row}


def test_while_the_alligator_is_up_start_opens_it_and_back_dismisses_it(
    actions: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bar_tool, "answer_gator", lambda start, now: actions.append(start) or "")
    assert apply_input(START, Dial(), 0.0, gator=True)
    assert apply_input(BACK, Dial(), 0.0, gator=True)
    assert apply_input(OK, Dial(), 0.0, gator=True)  # the wheel press still focuses
    assert actions == [True, False, "FOCUS 60"]


def test_start_opens_and_clears_the_shown_wake_and_keeps_it_when_opening_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    item = {"id": "zeller", "woke": {"at": "x", "trigger": "reply", "why": "toy"}, "tier": "week"}
    cleared: list[str] = []
    monkeypatch.setattr(bar_tool.park, "load", lambda: [item])
    monkeypatch.setattr(
        bar_tool.park, "clear_wake", lambda i, outcome, now: cleared.append(outcome)
    )
    monkeypatch.setattr(bar_tool, "open_item", lambda i: "Opened it.")
    now = datetime(2026, 1, 5, tzinfo=UTC)
    assert bar_tool.answer_gator(True, now) == "Opened it."
    assert bar_tool.answer_gator(False, now) == "Dismissed zeller."

    def refuse(i: dict) -> str:
        raise click.ClickException("toy cwd is gone")

    monkeypatch.setattr(bar_tool, "open_item", refuse)
    assert "Could not open zeller" in bar_tool.answer_gator(True, now)
    assert cleared == ["opened", "dismissed"]
