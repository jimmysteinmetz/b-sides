"""Tests for sweep and focus countdowns. Files live in tmp_path; no Shortcut is ever run."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import countdown
from tools import bar as bar_tool

NOW = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)


class Files:
    def __init__(self, tmp_path: Path) -> None:
        self.state, self.log = tmp_path / "countdown.json", tmp_path / "log.jsonl"
        self.shortcuts: list[str] = []

    def kw(self) -> dict:
        return {"path": self.state, "log_path": self.log, "shortcut": self.shortcuts.append}

    def events(self) -> list[dict]:
        return [json.loads(line) for line in self.log.read_text().splitlines()]


@pytest.fixture
def files(tmp_path: Path) -> Files:
    return Files(tmp_path)


def test_start_saves_the_countdown_logs_it_and_turns_do_not_disturb_on(files: Files) -> None:
    cd = countdown.start("FOCUS", 60, NOW, **files.kw())
    assert countdown.current(files.state) == cd
    assert cd.end == NOW + timedelta(minutes=60)
    assert files.shortcuts == [countdown.FOCUS_ON]
    assert files.events() == [
        {"event": "start", "at": "2026-01-05T10:00:00+00:00", "kind": "focus", "minutes": 60}
    ]


def test_minutes_left_round_up_so_the_last_minute_reads_one() -> None:
    cd = countdown.Countdown("SWEEP", NOW, NOW + timedelta(minutes=20))
    assert cd.left_min(NOW) == 20
    assert cd.left_min(NOW + timedelta(minutes=19, seconds=1)) == 1
    assert cd.left_min(NOW + timedelta(minutes=25)) == 0
    assert not cd.over(NOW + timedelta(minutes=19)) and cd.over(NOW + timedelta(minutes=20))


def test_a_countdown_that_ran_out_during_sleep_is_logged_as_ending_on_time(files: Files) -> None:
    countdown.start("SWEEP", 20, NOW, **files.kw())
    cd = countdown.finish(NOW + timedelta(hours=2), **files.kw())
    assert cd is not None and cd.kind == "SWEEP"
    assert countdown.current(files.state) is None
    assert files.shortcuts == [countdown.FOCUS_ON, countdown.FOCUS_OFF]
    end = files.events()[-1]
    assert end["at"] == "2026-01-05T10:20:00+00:00"
    assert (end["how"], end["minutes"]) == ("done", 20)


def test_cancel_logs_the_time_actually_spent(files: Files) -> None:
    countdown.start("FOCUS", 60, NOW, **files.kw())
    countdown.finish(NOW + timedelta(minutes=25), cancelled=True, **files.kw())
    end = files.events()[-1]
    assert (end["how"], end["minutes"]) == ("cancelled", 25)


def test_finish_without_a_countdown_does_nothing(files: Files) -> None:
    assert countdown.finish(NOW, cancelled=True, **files.kw()) is None
    assert files.shortcuts == [] and not files.log.exists()


def test_starting_over_a_running_countdown_ends_it_first(files: Files) -> None:
    countdown.start("SWEEP", 20, NOW, **files.kw())
    countdown.start("FOCUS", 60, NOW + timedelta(minutes=5), **files.kw())
    assert countdown.current(files.state).kind == "FOCUS"
    assert [(e["event"], e.get("how")) for e in files.events()] == [
        ("start", None),
        ("end", "replaced"),
        ("start", None),
    ]
    # Do Not Disturb simply stays on across the switch
    assert files.shortcuts == [countdown.FOCUS_ON, countdown.FOCUS_ON]


def test_a_missing_or_damaged_file_means_no_countdown(files: Files) -> None:
    assert countdown.current(files.state) is None
    for bad in ("", "[]", '{"kind": "FOCUS"}', '{"kind": "FOCUS", "start": "x", "end": "y"}'):
        files.state.write_text(bad)
        assert countdown.current(files.state) is None


def test_the_focus_line_holds_for_the_day_it_was_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bar_tool, "FOCUS_LINE_FILE", tmp_path / "focus-line.json")
    assert bar_tool.load_focus_line(NOW) is None
    bar_tool.FOCUS_LINE_FILE.write_text('{"date": "2026-01-05", "text": "Estimate"}')
    assert bar_tool.load_focus_line(NOW) == "Estimate"
    assert bar_tool.load_focus_line(NOW + timedelta(days=1)) is None


def test_focus_today_counts_todays_focus_blocks_and_the_running_one(files: Files) -> None:
    def ran(kind: countdown.Kind, start_min: int, end_min: int | None, plan: int = 60) -> None:
        countdown.start(kind, plan, NOW + timedelta(minutes=start_min), **files.kw())
        if end_min is not None:
            when = NOW + timedelta(minutes=end_min)
            countdown.finish(when, cancelled=end_min - start_min < plan, **files.kw())

    ran("FOCUS", -24 * 60, -23 * 60)  # yesterday
    ran("SWEEP", 0, 20, plan=20)
    ran("FOCUS", 30, 45)  # cancelled after 15
    ran("FOCUS", 60, 60)  # cancelled at once: not a block
    ran("FOCUS", 90, None)  # still running
    assert countdown.focus_today(NOW + timedelta(minutes=100), files.log, files.state) == [15, 10]


class FakeCaffeinate:
    def __init__(self, args: list[str]) -> None:
        self.args, self.stopped = args, False

    def terminate(self) -> None:
        self.stopped = True

    def wait(self) -> None:
        pass


def test_awake_holds_sleep_off_until_the_countdown_ends_and_follows_a_change() -> None:
    spawned: list[FakeCaffeinate] = []
    awake = countdown.Awake(spawn=lambda args: spawned.append(FakeCaffeinate(args)) or spawned[-1])
    end = NOW + timedelta(minutes=20)
    awake.until(end, NOW)
    awake.until(end, NOW + timedelta(minutes=5))  # same countdown: nothing new
    assert [p.args for p in spawned] == [["caffeinate", "-i", "-t", "1200"]]
    awake.until(NOW + timedelta(minutes=60), NOW)  # replaced by a focus countdown
    assert spawned[0].stopped and spawned[1].args[-1] == "3600"
    awake.until(None, NOW)  # cancelled
    assert spawned[1].stopped and len(spawned) == 2
