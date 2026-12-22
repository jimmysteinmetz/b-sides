"""Tests for the agent queue CLI rendering. All data is invented; cmux is never called."""

from __future__ import annotations

import functools
import json
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import click
import pytest
from click.testing import CliRunner

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import closeout, countdown, park, purgerun
from lib.cmux import CmuxError
from lib.handoff import Card
from tools import agent_queue

NOW = datetime(2026, 1, 5, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def no_calendar(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent_queue, "_runway", lambda: None)
    monkeypatch.setattr(agent_queue, "_wakes", list)  # nor this machine's park list
    # nor the daemon's saved characters or a running countdown from this machine
    monkeypatch.setattr(agent_queue, "load_cast", lambda: {})
    monkeypatch.setattr(agent_queue.countdown, "current", lambda *_, **__: None)
    # nor this machine's running sessions, and no test closes a real tab by accident
    monkeypatch.setattr(agent_queue, "live_sessions", lambda: {})
    monkeypatch.setattr(agent_queue, "close_tab", lambda *_: pytest.fail("closed a tab"))


def _card(title: str, state: str, minutes_ago: int, **fields: object) -> Card:
    return Card(
        title=title,
        state=state,  # type: ignore[arg-type]
        since=NOW - timedelta(minutes=minutes_ago),
        workspace_ref="workspace:1",
        surface_ref="surface:1",
        session_id=title,
        **fields,
    )


CARDS = [
    _card(
        "alpha 12",
        "asked",
        22,
        goal="swap polling for the toy event stream",
        needs="pick where the cursor file lives",
    ),
    _card(
        "bravo review",
        "done",
        14,
        goal="estimate for the toy audit",
        check="hours on same basis as features: YES",
        needs="review only",
    ),
    _card("charlie", "done", 3, last_line="Finished the toy migration."),
]

EXPECTED = """\
QUEUE   3 waiting

1  alpha 12            asked you    22m
   Goal:  swap polling for the toy event stream
   Needs: pick where the cursor file lives

2  bravo review        done         14m
   Goal:  estimate for the toy audit
   Check: hours on same basis as features: YES
   Needs: review only

3  charlie             done          3m
   Last:  Finished the toy migration.

[1-9] jump   [s] sweep   [f] focus   [r] refresh   [q] quit"""


def test_render_matches_approved_layout() -> None:
    assert agent_queue.render(CARDS, NOW, footer=True) == EXPECTED


def test_wakes_come_first_and_take_the_first_numbers() -> None:
    woke = {"at": "2026-01-05T11:50:00+00:00", "trigger": "reply", "why": "Toy replied"}
    gator = {"id": "zeller", "tier": "week", "title": "Toy data", "line": "toy line", "woke": woke}
    fyi = gator | {"id": "tjd", "woke": woke | {"trigger": "fyi", "from": "Toy Person"}}
    lines = agent_queue.render(CARDS[:1], NOW, footer=True, wakes=[gator, fyi]).splitlines()
    assert lines[2] == "1  ALLIGATOR  zeller              reply        10m   Toy data"
    assert lines[3:5] == ["   Why:   Toy replied", "   Item:  toy line"]
    assert lines[6].startswith("2  WAKE       tjd                 fyi")
    assert "   From:  Toy Person" in lines
    assert any(line.startswith("3  alpha 12") for line in lines)
    assert (
        lines[-1] == "[1-9] jump   [s] sweep   [f] focus   [x] dismiss 1   [r] refresh   [q] quit"
    )


def test_render_wraps_long_values_and_truncates_titles() -> None:
    card = _card("a-very-long-session-title-indeed", "done", 1, needs="word " * 30)
    lines = agent_queue.render([card], NOW, width=40).splitlines()
    assert lines[2].startswith("1  a-very-long-sessio… done")
    assert lines[3].startswith("   Needs: word")
    assert all(len(line) <= 40 for line in lines[3:])
    assert lines[4].startswith(" " * 10)
    assert len(lines) == 6 and lines[-1].endswith("…")


def test_render_empty_queue() -> None:
    assert agent_queue.render([], NOW) == "QUEUE   0 waiting"
    assert agent_queue.render([], NOW, runway=15) == "QUEUE   0 waiting   15m free"


TIMED = [
    _card("alpha 12", "asked", 22, needs="allow Bash: run toy tests", minutes=1, client="acme"),
    _card("bravo review", "done", 14, needs="pick a page size", minutes=20),
    _card("charlie", "done", 3, needs="review only", minutes=10),
    _card("delta", "done", 2, last_line="Finished the toy migration."),
]


def test_render_shows_time_client_and_what_fits_before_the_next_call() -> None:
    lines = agent_queue.render(TIMED, NOW, runway=15).splitlines()
    assert lines[0] == "QUEUE   4 waiting   15m free   fits: 1, 3"
    assert lines[2] == "1  alpha 12            asked you    22m   takes 1m    acme"
    assert lines[5] == "2  bravo review        done         14m   takes 20m"
    assert lines[-2] == "4  delta               done          2m"


@pytest.mark.parametrize(
    ("due", "expected"),
    [
        (date(2026, 1, 2), "overdue"),
        (date(2026, 1, 5), "due today"),
        (date(2026, 1, 6), "due tomorrow"),
        (date(2026, 1, 9), "due Fri"),
        (date(2026, 2, 4), "due Feb 4"),
    ],
)
def test_due_label(due: date, expected: str) -> None:
    assert agent_queue.due_label(due, date(2026, 1, 5)) == expected


def test_render_shows_the_deadline_beside_the_client() -> None:
    card = _card("alpha", "done", 3, minutes=5, client="acme", due=date(2026, 1, 9))
    row = agent_queue.render([card, _card("bravo", "done", 2, due=date(2026, 1, 5))], NOW)
    assert "takes 5m    acme, due Fri" in row
    assert row.splitlines()[-1].endswith("2m               due today")


def test_fits_takes_cards_in_queue_order_and_skips_unestimated_ones() -> None:
    assert agent_queue.fits(TIMED, 40) == [1, 2, 3]
    assert agent_queue.fits(TIMED, 25) == [1, 2]
    assert agent_queue.fits(TIMED, 0) == []
    assert agent_queue.render(TIMED[1:], NOW, runway=5).startswith(
        "QUEUE   3 waiting   5m free   fits: none"
    )
    assert "fits" not in agent_queue.render(TIMED[3:], NOW, runway=30)


def test_once_prints_without_reading_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent_queue, "load_queue", lambda: CARDS)
    monkeypatch.setattr(agent_queue.click, "getchar", pytest.fail)
    result = CliRunner().invoke(agent_queue.cli, ["--once"])
    assert result.exit_code == 0
    assert result.output.startswith("QUEUE   3 waiting\n")
    monkeypatch.setattr(agent_queue, "_runway", lambda: 45)
    result = CliRunner().invoke(agent_queue.cli, ["--once"])
    assert result.output.startswith("QUEUE   3 waiting   45m free\n")
    assert "[1-9] jump" not in result.output


def test_non_tty_behaves_like_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent_queue, "load_queue", lambda: CARDS)
    monkeypatch.setattr(agent_queue.click, "getchar", pytest.fail)
    result = CliRunner().invoke(agent_queue.cli, [])
    assert result.exit_code == 0
    assert "charlie" in result.output


def test_cmux_unavailable_is_one_line_and_nonzero(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom() -> list[Card]:
        raise CmuxError("Socket not found at /tmp/none.sock")

    monkeypatch.setattr(agent_queue, "load_queue", boom)
    result = CliRunner().invoke(agent_queue.cli, ["--once"])
    assert result.exit_code == 1
    assert result.output.strip().splitlines() == [
        "Error: cmux unavailable: Socket not found at /tmp/none.sock"
    ]
    assert "Traceback" not in result.output


def test_render_names_each_sessions_character_when_the_daemon_has_cast_it() -> None:
    out = agent_queue.render(CARDS[:2], NOW, cast={"alpha 12": "BLIP"})
    assert "1  Blip       alpha 12" in out
    assert "2             bravo review" in out


def test_render_shows_a_running_countdown_in_the_header() -> None:
    timer = countdown.Countdown("FOCUS", NOW - timedelta(minutes=8), NOW + timedelta(minutes=52))
    assert agent_queue.render(CARDS, NOW, timer=timer).splitlines()[0].endswith("focus 52m left")
    ended = countdown.Countdown("SWEEP", NOW - timedelta(minutes=20), NOW)
    assert "left" not in agent_queue.render(CARDS, NOW, timer=ended).splitlines()[0]


def test_eod_asks_each_session_saves_uploads_and_ends_any_countdown(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    save = closeout.save
    monkeypatch.setattr(agent_queue, "load_open", lambda: CARDS)
    monkeypatch.setattr(closeout, "previous", lambda: (None, {}))
    monkeypatch.setattr(closeout, "save", lambda entries, now: save(entries, now, tmp_path))
    uploaded: list[Path] = []
    monkeypatch.setattr(closeout, "upload", lambda p: uploaded.append(p) or "gs://toy/x.json")
    finished: list[bool] = []
    monkeypatch.setattr(countdown, "finish", lambda now, cancelled: finished.append(cancelled))

    # alpha: type a step; bravo: Enter keeps its Needs line; charlie: finished.
    result = CliRunner().invoke(agent_queue.cli, ["--eod"], input="answer alpha\n\nd\nn\n")
    assert result.exit_code == 0, result.output
    assert "Next [Needs]:" in result.output  # Enter keeps the Needs line the card shows
    [path] = uploaded
    entries = json.loads(path.read_text())["sessions"]
    assert [(e["title"], e["next"], e["finished"]) for e in entries] == [
        ("alpha 12", "answer alpha", False),
        ("bravo review", "review only", False),
        ("charlie", None, True),
    ]
    assert finished == [True]
    assert "2 carried over, 0 parked, 1 finished" in result.output
    assert "Close 0 parked and 1 finished tabs? [Y/n]" in result.output


class FakePark:
    """Stands in for a headless park run: it writes what `park record` would, or fails."""

    folder: Path
    calls: list[tuple[list[str], str | None, dict[str, str]]]
    ok = True
    report = "Error: No conversation found with that session ID\nSafe to close this tab.\n"

    def __init__(self, argv: list[str], cwd: str | None, env: dict[str, str], **kw: object):
        FakePark.calls.append((argv, cwd, env))
        session = argv[argv.index("--resume") + 1]
        created = datetime.now().astimezone().isoformat(timespec="seconds")
        if FakePark.ok:
            for name, kind in (("zeller", "session"), ("cupps", "task"), ("watford", "task")):
                item = {
                    "id": name,
                    "kind": kind,
                    "session": session,
                    "tier": "week",
                    "line": f"toy {kind} line",
                    "created": created,
                }
                (FakePark.folder / f"{name}.json").write_text(json.dumps(item))
        else:
            kw["stdout"].write(FakePark.report)  # type: ignore[union-attr]
        self.code = 0 if FakePark.ok else 1

    def poll(self) -> int:
        return self.code


@pytest.fixture
def eod(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, list]:
    """A close-out over CARDS with parks faked, saving to tmp_path; collects closed tabs."""
    save = closeout.save
    monkeypatch.setattr(agent_queue, "load_open", lambda: CARDS)
    monkeypatch.setattr(closeout, "previous", lambda: (None, {}))
    monkeypatch.setattr(closeout, "save", lambda entries, now: save(entries, now, tmp_path))
    monkeypatch.setattr(closeout, "upload", lambda p: "gs://toy/x.json")
    monkeypatch.setattr(countdown, "finish", lambda now, cancelled: None)
    monkeypatch.setattr(agent_queue.park, "FOLDER", tmp_path / "park")
    monkeypatch.setattr(agent_queue.park, "SKILL", tmp_path / "SKILL.md")
    agent_queue.park.SKILL.write_text("Park with tags: $ARGUMENTS")
    (tmp_path / "park").mkdir()
    FakePark.folder, FakePark.calls, FakePark.ok = tmp_path / "park", [], True
    monkeypatch.setattr(agent_queue.subprocess, "Popen", FakePark)
    closed: list[str] = []
    monkeypatch.setattr(agent_queue, "close_tab", lambda ws, surface: closed.append(surface))
    return {"closed": closed}


def _saved(tmp_path: Path) -> list[dict]:
    [path] = tmp_path.glob("*.json")
    return json.loads(path.read_text())["sessions"]


def test_eod_p_parks_in_the_background_then_closes_parked_and_finished_tabs(
    eod: dict[str, list], tmp_path: Path
) -> None:
    # alpha: park with a tag; bravo: Enter keeps its step; charlie: finished; then close.
    result = CliRunner().invoke(agent_queue.cli, ["--eod"], input="p #toy\n\nd\ny\n")
    assert result.exit_code == 0, result.output
    [(argv, cwd, env)] = FakePark.calls
    assert argv[:3] == ["claude", "-p", "Park with tags: #toy"] and "alpha 12" in argv
    assert env["CMUX_CLAUDE_HOOKS_DISABLED"] == "1"
    assert "Parking: 1 of 1 runs ended" in result.output
    assert "Parked zeller (week): toy session line (+2 tasks)" in result.output
    assert [(e["title"], e["parked"], e["next"], e["finished"]) for e in _saved(tmp_path)] == [
        ("alpha 12", "zeller", None, False),
        ("bravo review", None, "review only", False),
        ("charlie", None, None, True),
    ]
    assert "1 carried over, 1 parked, 1 finished" in result.output
    assert "Close 1 parked and 1 finished tabs? [Y/n]" in result.output
    assert eod["closed"] == ["surface:1", "surface:1"]


def test_eod_a_failed_park_keeps_its_tab_and_says_why(eod: dict[str, list], tmp_path: Path) -> None:
    FakePark.ok = False
    result = CliRunner().invoke(agent_queue.cli, ["--eod"], input="p\n\n\n")
    assert result.exit_code == 0, result.output
    # the report's first line says why; its last line is only a sign-off
    assert "Not parked: alpha 12: Error: No conversation found with that session ID\n" in (
        result.output
    )
    assert "   Log: " in result.output and "Safe to close" not in result.output
    alpha = _saved(tmp_path)[0]
    assert (alpha["parked"], alpha["next"]) == (None, "Park it: the close-out park did not finish")
    assert "Close " not in result.output and eod["closed"] == []


def test_eod_never_closes_a_session_working_or_waiting_right_now(
    eod: dict[str, list], monkeypatch: pytest.MonkeyPatch
) -> None:
    live = {"alpha 12": {"status": "waiting"}, "charlie": {"status": "busy"}}
    monkeypatch.setattr(agent_queue, "live_sessions", lambda: live)
    result = CliRunner().invoke(agent_queue.cli, ["--eod"], input="p\nd\nd\ny\n")
    assert result.exit_code == 0, result.output
    assert "Close 0 parked and 1 finished tabs? [Y/n]" in result.output
    assert eod["closed"] == ["surface:1"]  # bravo only


def test_eod_keeps_the_local_file_when_the_upload_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    save = closeout.save
    monkeypatch.setattr(agent_queue, "load_open", lambda: CARDS[2:])
    monkeypatch.setattr(closeout, "previous", lambda: (None, {}))
    monkeypatch.setattr(closeout, "save", lambda entries, now: save(entries, now, tmp_path))
    monkeypatch.setattr(countdown, "finish", lambda now, cancelled: None)

    def offline(path: Path) -> str:
        raise OSError("no network")

    monkeypatch.setattr(closeout, "upload", offline)
    result = CliRunner().invoke(agent_queue.cli, ["--eod"], input="\n")
    assert result.exit_code == 0
    assert "Upload failed, kept locally: OSError: no network" in result.output
    assert len(list(tmp_path.glob("*.json"))) == 1


def test_eod_a_session_already_parked_counts_as_parked(
    eod: dict[str, list], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The skill finds alpha parked this morning, adds nothing, and says so.
    FakePark.ok = False
    monkeypatch.setattr(FakePark, "report", "Nothing new since the last park.\n")
    item = {"id": "hulls", "kind": "session", "session": "alpha 12", "tier": "week"}
    item |= {"line": "toy earlier park", "created": "2026-01-05T09:00:00+00:00"}
    (tmp_path / "park" / "hulls.json").write_text(json.dumps(item))
    result = CliRunner().invoke(agent_queue.cli, ["--eod"], input="p\n\n\ny\n")
    assert result.exit_code == 0, result.output
    assert "Already parked hulls (week): toy earlier park\n" in result.output
    assert (_saved(tmp_path)[0]["parked"], _saved(tmp_path)[0]["next"]) == ("hulls", None)
    assert eod["closed"] == ["surface:1"]


def test_morning_lists_what_was_carried_over_then_soon_parks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    entries = [
        closeout.entry(CARDS[0], "pick the cursor file"),
        closeout.entry(CARDS[1], "d"),
        closeout.entry(CARDS[2], "p") | {"parked": "zeller"},
        closeout.entry(_card("delta", "done", 1), "p") | {"next": "Park it"},
    ]
    closeout.save(entries, datetime(2026, 1, 2, 17, 30, tzinfo=UTC), tmp_path / "closeout")
    previous = closeout.previous
    monkeypatch.setattr(closeout, "previous", lambda: previous(tmp_path / "closeout"))
    monkeypatch.setattr(agent_queue.park, "load", lambda: items)
    made = "2026-01-02T17:00:00+00:00"
    items = [
        {
            "id": "rice",
            "kind": "session",
            "session": "delta",
            "tier": "week",
            "line": "toy d",
            "woke": {"at": "2026-01-05T11:00:00+00:00", "trigger": "fyi", "why": "Toy cc'd him"},
        },
        {"id": "ware", "kind": "task", "session": "x", "tier": "soon", "line": "undated"},
        {
            "id": "kopp",
            "kind": "task",
            "session": "x",
            "tier": "soon",
            "line": "due",
            "due": "2026-01-06",
        },
        {"id": "hunter", "kind": "task", "session": "x", "tier": "week", "line": "not soon"},
    ]
    items = [i | {"created": made} for i in items]
    lines = click.unstyle(agent_queue.morning(NOW, 80)).splitlines()
    assert lines[:15] == [
        "MORNING   2 carried over from Fri Jan 2",
        "",
        "1  alpha 12",
        "   Next:   pick the cursor file",
        "",
        "2  delta",
        "   Next:   Park it",
        "   Parked: rice (week): toy d",
        "",
        "WOKE   1",
        "1  WAKE       rice                fyi           1h",
        "   Why:   Toy cc'd him",
        "   Item:  toy d",
        "",
        "SOON ON THE PARK LIST   2",
    ]
    assert [line.split()[:3] for line in lines[15:]] == [  # dated first, week items left out
        ["kopp", "soon", "due"],
        ["ware", "soon", "undated"],
    ]


def test_morning_before_any_close_out(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(closeout, "previous", lambda: (None, {}))
    result = CliRunner().invoke(agent_queue.cli, ["--morning"])
    assert result.exit_code == 0 and result.output == "No close-out saved yet.\n"


def _parked(name: str, line: str, n: int, purges: int = 0, kind: str = "task") -> dict:
    return {
        "id": name,
        "kind": kind,
        "title": "Toy work",
        "line": line,
        "tier": "week",
        "session": f"session-{name}",
        "cwd": "/work/toy",
        "created": f"2026-01-0{n}T10:00:00+00:00",
        "purges": purges,
    }


def test_purge_keeps_finishes_drops_archives_resumes_and_flips_enter_after_two_purges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "park"
    folder.mkdir()
    items = [
        _parked("alpha", "Write the toy runbook", 1),
        _parked("beta", "Ask about toy quotas", 2, purges=2),
        _parked("gamma", "Close the toy ticket", 3),
        _parked("delta", "An old toy idea", 4, purges=2),
        _parked("eps", "Pick the toy pipeline back up", 5, purges=1, kind="session"),
        _parked("zeta", "A toy idea for later", 6),
    ]
    for item in items:
        park.save(item, folder)
    load = park.load
    monkeypatch.setattr(park, "load", lambda *_: load(folder))  # find() reaches it too
    for name in ("save", "done", "archive", "parked_session"):
        monkeypatch.setattr(park, name, functools.partial(getattr(park, name), folder=folder))
    monkeypatch.setattr(purgerun, "scan", lambda *_: ({}, "Scanned 0 of 5."))
    purged = tmp_path / "purge.json"
    monkeypatch.setattr(park, "mark_purged", functools.partial(park.mark_purged, path=purged))
    monkeypatch.setattr(park, "expires_in", lambda *_: 3)
    monkeypatch.setattr(park, "wake_tally", lambda since: ["reply: 2 opened", "fyi: 1 dismissed"])
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(agent_queue, "open_tabs", dict)
    monkeypatch.setattr(agent_queue, "launch", lambda *_, **__: (tmp_path, ["claude", "x"], None))
    opened: list[tuple] = []
    monkeypatch.setattr(agent_queue, "new_workspace", lambda *a, **kw: opened.append((a, kw)))
    keys = iter("r\r\rdka")  # the session sorts first
    monkeypatch.setattr(agent_queue.click, "getchar", lambda: next(keys))

    agent_queue.purge()

    out = capsys.readouterr().out
    left = {i["id"]: i["purges"] for i in park.load()}
    assert left == {"alpha": 1, "delta": 3, "eps": 0}  # beta dropped by Enter, gamma done
    outcomes = {
        p.stem.split("-")[1]: json.loads(p.read_text())["outcome"] for p in folder.glob("done/*")
    }
    assert outcomes == {"beta": "dropped", "gamma": "done"}
    assert [i["line"] for i in load(folder / park.ARCHIVE)] == ["A toy idea for later"]
    assert "a archive (maybe later)" in out and "`vamp unarchive <name>`" in out
    assert opened == [((str(tmp_path), "claude x", "Toy work"), {"focus": False})]
    assert "Wakes since the last purge: reply: 2 opened; fyi: 1 dismissed." in out
    assert out.count("Enter drop") == 2 and "expires in 3 days" in out
    assert "Purged 6 of 6: 1 resumed, 2 kept, 1 dropped, 1 done, 1 archived." in out
    assert park.last_purge(purged) is not None


def test_purge_heads_each_topic_shows_news_and_does_tasks_in_the_background(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "park"
    folder.mkdir()
    session = _parked("eps", "Toy pipeline; waits on Sam", 1, kind="session") | {
        "brief": "Goal: build the toy pipeline\nmore",
        "wake": "Sam sends the toy credentials",
        "open": ["Rename the toy column", "Tidy the toy notes"],
    }
    closed = _parked("rho", "Toy report", 2, kind="session") | {
        "title": "Toy report",
        "brief": "Goal: ship the toy report",
        "wake": "Ann reviews it",
        "outcome": "done",
        "closed": "2026-01-05T10:00:00+00:00",
    }
    items = [
        session,
        _parked("alpha", "Move TOY-9 to Done", 3) | {"session": "session-eps", "project": "toy"},
        _parked("zeta", "ticket?: toy report export", 4)
        | {"title": "Toy report", "project": "report"},
        _parked("omega", "A loose toy idea", 5) | {"title": "Loose", "project": "tools"},
    ]
    items[2]["session"] = "session-rho"
    for item in items:
        park.save(item, folder)
    park.done(closed, datetime(2026, 1, 5, tzinfo=UTC), folder)
    load = park.load
    monkeypatch.setattr(park, "load", lambda *_: load(folder))
    for name in ("save", "done", "archive", "parked_session"):
        monkeypatch.setattr(park, name, functools.partial(getattr(park, name), folder=folder))
    monkeypatch.setattr(park, "mark_purged", lambda *_: None)
    monkeypatch.setattr(park, "expires_in", lambda *_: 20)
    monkeypatch.setattr(park, "wake_tally", lambda since: [])
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(agent_queue, "open_tabs", dict)
    boards = tmp_path / "boards.json"
    boards.write_text(json.dumps({"toy": "TOY", "report": "REP", "tools": "none"}))
    monkeypatch.setattr(park, "BOARDS_FILE", boards)
    done = {"status": "finished", "now": "TOY-9 Done 01-04 (Jira)", "do": "move TOY-9 to Done"}
    news = {"alpha": done, "zeta": {"status": "quiet", "do": "", "same_as": "alpha"}}
    monkeypatch.setattr(purgerun, "scan", lambda *_: (news, "Scanned 4 of 4: 1 with news."))
    started: dict[str, tuple] = {}

    def start(item: dict, context: str, project: str | None) -> tuple:
        started[item["id"]] = (context, project)
        return item["id"], tmp_path / "log"

    answers = {
        "alpha": (True, "moved TOY-9 to Done", []),
        "zeta": (True, "REP-12 created, in To Refine", ["https://jira.example/browse/REP-12"]),
    }
    monkeypatch.setattr(purgerun, "start", start)
    monkeypatch.setattr(
        purgerun, "finish", lambda proc, *_: dict(zip(("done", "said", "created"), answers[proc]))
    )
    # Topics sort by title: Loose (omega: no board and nothing a run can do, so t and g are
    # ignored), Toy report (zeta), then Toy work (eps, then alpha).
    keys = iter("tg\rgt\rg")
    monkeypatch.setattr(agent_queue.click, "getchar", lambda: next(keys))

    agent_queue.purge()

    out = click.unstyle(capsys.readouterr().out)
    assert "━━ Toy work  (2 items)" in out and "━━ Loose  (1 item)" in out
    assert out.count("\n" + "#" * 20) == 4  # one rule above each card, the header under it
    assert "#\n━━ Loose" in out
    assert "Goal:       build the toy pipeline" in out
    assert out.count("Sam sends the toy credentials") == 1  # in the header, not on its card
    assert "Waiting on: Ann reviews it" in out  # from the closed session in done/
    assert "session closed as done 01-05" in out
    assert "Now:        Looks finished: TOY-9 Done 01-04 (Jira)" in out
    assert out.count("t ticket in TOY") == 1 and out.count("t ticket in REP") == 1
    assert out.count("g do it") == 1 and "in the background: move TOY-9 to Done" in out
    assert "Same as:    alpha, Move TOY-9 to Done (drop one)" in out
    assert "Open:       Rename the toy column\n               Tidy the toy notes" in out
    assert "Do exactly this and no more: move TOY-9 to Done" in started["alpha"][0]
    assert "Do exactly" not in started["zeta"][0]
    assert started["alpha"][1] is None and started["zeta"][1] == "REP"
    assert "That session was waiting on: Sam sends the toy credentials" in started["alpha"][0]
    assert "News found today: TOY-9 Done 01-04 (Jira)" in started["alpha"][0]
    assert "alpha: moved TOY-9 to Done" in out
    assert "zeta: REP-12 created, in To Refine\n      https://jira.example/browse/REP-12" in out
    assert out.count("https://") == 1  # only tickets created get a link
    assert "Purged 4 of 4: 2 kept, 2 started in the background." in out
    assert {i["id"] for i in park.load()} == {"eps", "omega"}
    outcomes = {
        p.stem.split("-")[1]: json.loads(p.read_text())["outcome"] for p in folder.glob("done/*")
    }
    assert outcomes == {"rho": "done", "alpha": "done", "zeta": "ticketed"}


def test_purge_needs_a_terminal() -> None:
    result = CliRunner().invoke(agent_queue.cli, ["--purge"])
    assert result.exit_code == 1 and "run it in a terminal" in result.output
