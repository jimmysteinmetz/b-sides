"""Tests for lib.handoff and lib.cmux. All data is invented; cmux is never called."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import cmux, handoff
from lib.handoff import Card, Handoff, format_age, order_cards, parse_handoff, read_transcript

T0 = datetime(2026, 1, 5, 12, 0, tzinfo=UTC)

# --- parse_handoff -------------------------------------------------------------------------


def test_parse_well_formed_block() -> None:
    text = (
        "Finished wiring the widget exporter.\n"
        "\n"
        "-- handoff --\n"
        "Goal: ship the widget exporter for the demo tenant\n"
        "Check: exports open in the viewer: YES, opened three samples\n"
        "Needs you: choose the default page size\n"
    )
    assert parse_handoff(text) == Handoff(
        goal="ship the widget exporter for the demo tenant",
        check="exports open in the viewer: YES, opened three samples",
        needs="choose the default page size",
    )


def test_parse_wrapped_values() -> None:
    text = (
        "-- handoff --\n"
        "Goal: migrate the sample ledger loader to the new\n"
        "  batch format without changing row counts\n"
        "Check: row counts match: YES, compared the two\n"
        "fixture runs\n"
        "Needs you: decide whether the old loader can be\n"
        "deleted now"
    )
    block = parse_handoff(text)
    assert block is not None
    assert block.goal == (
        "migrate the sample ledger loader to the new batch format without changing row counts"
    )
    assert block.check == "row counts match: YES, compared the two fixture runs"
    assert block.needs == "decide whether the old loader can be deleted now"


def test_parse_missing_check() -> None:
    block = parse_handoff("-- handoff --\nGoal: tidy the toy parser\nNeeds you: review only\n")
    assert block == Handoff(goal="tidy the toy parser", check=None, needs="review only")


def test_parse_absent_block() -> None:
    assert parse_handoff("All done, the toy parser is tidy.\nNeeds you: nothing") is None
    assert parse_handoff("") is None


def test_parse_uses_last_block_and_stops_at_blank_line() -> None:
    text = (
        "-- handoff --\nGoal: old goal\nNeeds you: old need\n"
        "more prose\n"
        "-- handoff --\nGoal: new goal\nNeeds you: pick a colour\n\nThanks!\n"
    )
    assert parse_handoff(text) == Handoff(goal="new goal", needs="pick a colour")


def test_parse_marker_without_fields() -> None:
    assert parse_handoff("-- handoff --\n\n") is None


def test_parse_time_line() -> None:
    block = parse_handoff("-- handoff --\nGoal: tidy\nNeeds you: pick one\nTime: 10m\n")
    assert block == Handoff(goal="tidy", needs="pick one", time="10m")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("10m", 10),
        ("~5 min, mostly reading", 5),
        ("1h", 60),
        ("60m+", 60),
        ("a while", None),
        (None, None),
    ],
)
def test_parse_minutes(text: str | None, expected: int | None) -> None:
    assert handoff.parse_minutes(text) == expected


def test_parse_due_line() -> None:
    block = parse_handoff("-- handoff --\nGoal: tidy\nDue: 2026-01-09 (the toy demo)\n")
    assert block is not None and block.due == "2026-01-09 (the toy demo)"
    assert handoff.parse_due(block.due) == date(2026, 1, 9)
    assert handoff.parse_due("Friday") is None
    assert handoff.parse_due("2026-13-45") is None
    assert handoff.parse_due(None) is None


def test_client_comes_from_the_working_directory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(handoff, "CLIENTS_DIR", Path("/work/clients"))
    assert handoff.client_of("/work/clients/acme/toy-api/src") == "acme"
    assert handoff.client_of("/work/clients") is None
    assert handoff.client_of("/work/internal/toy-tools") is None
    assert handoff.client_of(None) is None


# --- format_age / ordering -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("delta", "expected"),
    [
        (timedelta(seconds=30), "0m"),
        (timedelta(minutes=3), "3m"),
        (timedelta(minutes=59), "59m"),
        (timedelta(minutes=60), "1h"),
        (timedelta(hours=23, minutes=59), "23h"),
        (timedelta(days=1), "1d"),
        (timedelta(days=12, hours=5), "12d"),
        (timedelta(minutes=-5), "0m"),
    ],
)
def test_format_age(delta: timedelta, expected: str) -> None:
    assert format_age(T0 - delta, T0) == expected


def _card(
    title: str, state: str, minutes_ago: int, client: str | None = None, due: date | None = None
) -> Card:
    return Card(
        title=title,
        state=state,  # type: ignore[arg-type]
        since=T0 - timedelta(minutes=minutes_ago),
        workspace_ref="workspace:1",
        surface_ref="surface:1",
        session_id=title,
        client=client,
        due=due,
    )


def test_order_asked_first_then_oldest_wait() -> None:
    cards = [
        _card("done-new", "done", 3),
        _card("asked-new", "asked", 5),
        _card("done-old", "done", 90),
        _card("asked-old", "asked", 40),
    ]
    assert [c.title for c in order_cards(cards)] == [
        "asked-old",
        "asked-new",
        "done-old",
        "done-new",
    ]


def test_order_puts_client_work_ahead_of_older_internal_work() -> None:
    cards = [
        _card("done-internal-old", "done", 90),
        _card("done-client-new", "done", 3, client="acme"),
        _card("asked-internal", "asked", 5),
    ]
    assert [c.title for c in order_cards(cards)] == [
        "asked-internal",
        "done-client-new",
        "done-internal-old",
    ]


def test_order_puts_the_soonest_deadline_first_within_a_group() -> None:
    cards = [
        _card("client-no-date", "done", 90, client="acme"),
        _card("internal-due-later", "done", 5, due=date(2026, 1, 20)),
        _card("internal-due-soon", "done", 3, due=date(2026, 1, 6)),
        _card("asked-no-date", "asked", 1),
    ]
    assert [c.title for c in order_cards(cards)] == [
        "asked-no-date",
        "internal-due-soon",
        "internal-due-later",
        "client-no-date",
    ]


# --- transcripts ---------------------------------------------------------------------------


def _entry(role: str, blocks: list[dict], minutes_ago: int, sidechain: bool = False) -> dict:
    stamp = (T0 - timedelta(minutes=minutes_ago)).isoformat().replace("+00:00", "Z")
    return {
        "type": role,
        "isSidechain": sidechain,
        "timestamp": stamp,
        "message": {"role": role, "content": blocks},
    }


def _text(text: str) -> dict:
    return {"type": "text", "text": text}


def _tool_use(tool_id: str, name: str, tool_input: dict) -> dict:
    return {"type": "tool_use", "id": tool_id, "name": name, "input": tool_input}


def _tool_result(tool_id: str) -> dict:
    return {"type": "tool_result", "tool_use_id": tool_id, "content": "ok"}


def _write_jsonl(path: Path, entries: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(e) for e in entries) + "\n")
    return path


BLOCK = "Done.\n\n-- handoff --\nGoal: build the toy queue\nNeeds you: review only"
TIMED_BLOCK = BLOCK + "\nTime: 5m\nDue: 2026-01-09"


def test_transcript_finished_turn(tmp_path: Path) -> None:
    path = _write_jsonl(
        tmp_path / "t.jsonl",
        [
            {"type": "user", "message": {"role": "user", "content": "please build it"}},
            _entry("assistant", [_tool_use("t1", "Bash", {"command": "ls"})], 20),
            _entry("user", [_tool_result("t1")], 19),
            _entry("assistant", [_text(BLOCK)], 18),
            _entry("assistant", [_text("subagent chatter")], 17, sidechain=True),
            {"type": "ai-title", "aiTitle": "ignored"},
        ],
    )
    tail = read_transcript(path)
    assert tail.final_text == BLOCK
    assert tail.final_at == T0 - timedelta(minutes=18)
    assert tail.handoff == Handoff(goal="build the toy queue", needs="review only")
    assert tail.pending_tool is None


def test_transcript_pending_question_keeps_earlier_goal(tmp_path: Path) -> None:
    question = {"questions": [{"question": "Which colour should the toy use?", "options": []}]}
    path = _write_jsonl(
        tmp_path / "t.jsonl",
        [
            _entry("assistant", [_text(BLOCK)], 60),
            {"type": "user", "message": {"role": "user", "content": "next step"}},
            _entry("assistant", [_text("One question first.")], 9),
            _entry("assistant", [_tool_use("q1", "AskUserQuestion", question)], 8),
        ],
    )
    tail = read_transcript(path)
    assert tail.pending_tool == "AskUserQuestion"
    assert tail.pending_at == T0 - timedelta(minutes=8)
    assert tail.final_text == "One question first."
    assert tail.handoff is not None and tail.handoff.goal == "build the toy queue"
    assert handoff.describe_ask(tail.pending_tool, tail.pending_input) == (
        "Which colour should the toy use?"
    )


def test_describe_ask_variants() -> None:
    assert handoff.describe_ask("ExitPlanMode", {"plan": "x"}) == "approve the plan"
    assert handoff.describe_ask("Bash", {"command": "make toy\nmore"}) == "allow Bash: make toy"
    assert handoff.describe_ask("Write", {"file_path": "/tmp/toy.txt"}) == (
        "allow Write: /tmp/toy.txt"
    )
    assert handoff.describe_ask("Agent", {"description": "scan toys"}) == (
        "a subagent is waiting on you: scan toys"
    )


# --- load_queue ----------------------------------------------------------------------------


def _session(claude_dir: Path, pid: int, session_id: str, status: str, **extra: object) -> None:
    record = {
        "pid": pid,
        "sessionId": session_id,
        "cwd": f"/work/{session_id}",
        "name": f"name-{session_id}",
        "status": status,
        "statusUpdatedAt": int((T0 - timedelta(minutes=1)).timestamp() * 1000),
        **extra,
    }
    path = claude_dir / "sessions" / f"{pid}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record))


def _transcript(claude_dir: Path, session_id: str, entries: list[dict]) -> None:
    _write_jsonl(claude_dir / "projects" / f"-work-{session_id}" / f"{session_id}.jsonl", entries)


@pytest.fixture
def fake_cmux(monkeypatch: pytest.MonkeyPatch) -> dict:
    state: dict = {"surfaces": [], "pending": set(), "unread": set(), "feed_calls": 0}

    def surfaces(ref: str) -> list[cmux.ClaudeSurface]:
        return [s for s in state["surfaces"] if s.workspace_ref == ref]

    def pending() -> set[str]:
        state["feed_calls"] += 1
        return state["pending"]

    monkeypatch.setattr(cmux, "workspace_refs", lambda: ["workspace:1", "workspace:2"])
    monkeypatch.setattr(cmux, "claude_surfaces", surfaces)
    monkeypatch.setattr(cmux, "pending_ask_sessions", pending)
    monkeypatch.setattr(cmux, "flagged_surfaces", lambda: state["unread"])
    monkeypatch.setattr(handoff, "_alive", lambda pid: pid != 999_999)
    return state


def _surface(ref: int, session_id: str, title: str, workspace: int = 1) -> cmux.ClaudeSurface:
    return cmux.ClaudeSurface(f"workspace:{workspace}", f"surface:{ref}", title, session_id)


def test_load_queue_states_and_order(
    tmp_path: Path, fake_cmux: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    question = {"questions": [{"question": "Ship the toy today?"}]}
    monkeypatch.setattr(handoff, "CLIENTS_DIR", Path("/work/clients"))
    _session(tmp_path, 101, "idle-a", "idle", cwd="/work/clients/acme/toy-api")
    _transcript(tmp_path, "idle-a", [_entry("assistant", [_text(TIMED_BLOCK)], 30)])
    _session(tmp_path, 102, "wait-b", "waiting", waitingFor="permission")
    _transcript(
        tmp_path, "wait-b", [_entry("assistant", [_tool_use("q", "AskUserQuestion", question)], 5)]
    )
    _session(tmp_path, 103, "busy-c", "busy")
    _transcript(tmp_path, "busy-c", [_entry("assistant", [_text("working")], 1)])
    _session(tmp_path, 104, "busy-feed-d", "busy")
    _transcript(
        tmp_path,
        "busy-feed-d",
        [_entry("assistant", [_tool_use("b", "Bash", {"description": "run toy tests"})], 2)],
    )
    _session(tmp_path, 105, "fresh-e", "idle")  # never prompted: no transcript
    _session(tmp_path, 999_999, "dead-f", "idle")
    _transcript(tmp_path, "dead-f", [_entry("assistant", [_text(BLOCK)], 50)])
    _session(tmp_path, 106, "plain-g", "shell")  # turn over, a shell still open in the tab
    _transcript(tmp_path, "plain-g", [_entry("assistant", [_text("\nAll set here.\nMore.")], 70)])
    _session(tmp_path, 107, "seen-h", "idle")  # finished, and the owner has looked at it
    _transcript(tmp_path, "seen-h", [_entry("assistant", [_text(BLOCK)], 90)])

    fake_cmux["surfaces"] = [
        _surface(1, "idle-a", "✳ alpha"),
        _surface(2, "wait-b", "bravo"),
        _surface(3, "busy-c", "◐ charlie"),
        _surface(4, "busy-feed-d", "delta", workspace=2),
        _surface(5, "fresh-e", "echo"),
        _surface(6, "dead-f", "foxtrot"),
        _surface(7, "plain-g", ""),
        _surface(8, "unknown-session", "golf"),
        _surface(9, "seen-h", "hotel"),
    ]
    fake_cmux["pending"] = {"busy-feed-d"}
    fake_cmux["unread"] = {f"surface:{n}" for n in range(1, 9)}

    cards, working = handoff.load_sessions(tmp_path)
    assert cards == handoff.load_queue(tmp_path)
    # Busy and not stopped on a prompt: working. "delta" is busy too, but it asked.
    assert [s.surface_ref for s in working] == ["surface:3"]

    assert [(c.title, c.state) for c in cards] == [
        ("bravo", "asked"),
        ("delta", "asked"),
        ("alpha", "done"),  # client work goes ahead of older internal work
        ("name-plain-g", "done"),
    ]
    bravo, delta, alpha, plain = cards
    assert [c.minutes for c in cards] == [2, 1, 5, None]  # question, permission, Time:, none
    assert [c.client for c in cards] == [None, None, "acme", None]
    assert [c.due for c in cards] == [None, None, date(2026, 1, 9), None]
    assert bravo.needs == "Ship the toy today?"
    assert bravo.since == T0 - timedelta(minutes=5)
    assert delta.needs == "allow Bash: run toy tests"
    assert (delta.workspace_ref, delta.surface_ref) == ("workspace:2", "surface:4")
    assert plain.last_line == "All set here." and plain.goal is None
    assert (alpha.goal, alpha.needs, alpha.last_line) == (
        "build the toy queue",
        "review only",
        None,
    )
    assert alpha.since == T0 - timedelta(minutes=30)


def test_load_open_lists_every_prompted_session_whatever_its_state(
    tmp_path: Path, fake_cmux: dict
) -> None:
    _session(tmp_path, 101, "seen-a", "idle")  # finished and already looked at
    _transcript(tmp_path, "seen-a", [_entry("assistant", [_text(BLOCK)], 90)])
    _session(tmp_path, 102, "busy-b", "busy")
    _transcript(tmp_path, "busy-b", [_entry("assistant", [_text("working")], 1)])
    _session(tmp_path, 103, "wait-c", "waiting")
    _transcript(tmp_path, "wait-c", [_entry("assistant", [_tool_use("p", "ExitPlanMode", {})], 5)])
    _session(tmp_path, 104, "fresh-d", "idle")  # never prompted
    _session(tmp_path, 999_999, "dead-e", "idle")
    _transcript(tmp_path, "dead-e", [_entry("assistant", [_text(BLOCK)], 50)])
    fake_cmux["surfaces"] = [_surface(1, "seen-a", "alpha")]  # the others run outside cmux

    cards = handoff.load_open(tmp_path)
    assert [(c.title, c.state) for c in cards] == [
        ("name-wait-c", "asked"),
        ("alpha", "done"),
        ("name-busy-b", "working"),
    ]
    assert cards[1].needs == "review only"


def test_load_open_without_cmux_names_sessions_themselves(
    tmp_path: Path, fake_cmux: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    def down() -> list[str]:
        raise cmux.CmuxError("Socket not found")

    monkeypatch.setattr(cmux, "workspace_refs", down)
    _session(tmp_path, 101, "seen-a", "idle")
    _transcript(tmp_path, "seen-a", [_entry("assistant", [_text(BLOCK)], 90)])
    assert [c.title for c in handoff.load_open(tmp_path)] == ["name-seen-a"]


def test_load_queue_skips_feed_when_nothing_is_busy(tmp_path: Path, fake_cmux: dict) -> None:
    _session(tmp_path, 101, "idle-a", "idle")
    _transcript(tmp_path, "idle-a", [_entry("assistant", [_text(BLOCK)], 30)])
    fake_cmux["surfaces"] = [_surface(1, "idle-a", "alpha")]
    fake_cmux["unread"] = {"surface:1"}
    assert len(handoff.load_queue(tmp_path)) == 1
    assert fake_cmux["feed_calls"] == 0


def test_load_queue_when_cmux_returns_nothing(tmp_path: Path, fake_cmux: dict) -> None:
    _session(tmp_path, 101, "idle-a", "idle")
    assert handoff.load_queue(tmp_path) == []


# --- lib.cmux against a faked CLI ----------------------------------------------------------


def _fake_run(monkeypatch: pytest.MonkeyPatch, returncode: int, stdout: str, stderr: str) -> None:
    def run(args: list[str], **_: object) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(args, returncode, stdout, stderr)

    monkeypatch.setattr(cmux.subprocess, "run", run)


def test_cmux_not_running_raises_cmux_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_run(monkeypatch, 1, "", "Error: Socket not found at /tmp/none.sock\n")
    with pytest.raises(cmux.CmuxError, match="Socket not found"):
        handoff.load_queue(Path("/nonexistent"))


def test_cmux_missing_from_path(monkeypatch: pytest.MonkeyPatch) -> None:
    def run(*_: object, **__: object) -> None:
        raise FileNotFoundError("cmux")

    monkeypatch.setattr(cmux.subprocess, "run", run)
    with pytest.raises(cmux.CmuxError, match="not found on PATH"):
        cmux.workspace_refs()


def test_cmux_non_json_output(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_run(monkeypatch, 0, "not json", "")
    with pytest.raises(cmux.CmuxError, match="non-JSON"):
        cmux.workspace_refs()


def test_claude_surfaces_parses_bindings_and_ignores_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = {
        "workspace_ref": "workspace:3",
        "surfaces": [
            {
                "ref": "surface:9",
                "title": "✳ toy",
                "resume_binding": {"kind": "claude", "checkpoint_id": "sess-1"},
            },
            {"ref": "surface:10", "title": "shell", "resume_binding": None},
            {"ref": "surface:11", "title": "web", "type": "browser"},
        ],
    }
    _fake_run(monkeypatch, 0, json.dumps(payload), "")
    assert cmux.claude_surfaces("workspace:3") == [
        cmux.ClaudeSurface("workspace:3", "surface:9", "✳ toy", "sess-1")
    ]
    # An unknown ref makes cmux answer for the caller's workspace instead; ignore that.
    assert cmux.claude_surfaces("workspace:99") == []


def test_pending_ask_sessions(monkeypatch: pytest.MonkeyPatch) -> None:
    items = [
        {"kind": "question", "status": "pending", "workstream_id": "claude-s1"},
        {"kind": "permissionRequest", "status": "pending", "workstream_id": "claude-s2"},
        {"kind": "question", "status": "expired", "workstream_id": "claude-s3"},
        {"kind": "stop", "status": "telemetry", "workstream_id": "claude-s4"},
        {"kind": "exitPlan", "status": "pending", "workstream_id": "other-s5"},
    ]
    _fake_run(monkeypatch, 0, json.dumps({"items": items}), "")
    assert cmux.pending_ask_sessions() == {"s1", "s2"}


def test_flagged_surfaces_are_unread_or_still_needing_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    items = [
        {"surface_ref": "surface:1", "is_read": False, "subtitle": "Completed in toy-api"},
        {"surface_ref": "surface:2", "is_read": True, "subtitle": "Completed in toy-api"},
        {"surface_ref": "surface:3", "is_read": True, "subtitle": "Waiting"},
        {"is_read": False},
    ]
    _fake_run(monkeypatch, 0, json.dumps({"notifications": items}), "")
    assert cmux.flagged_surfaces() == {"surface:1", "surface:3"}


def test_alive_for_this_process() -> None:
    assert handoff._alive(os.getpid())
    assert not handoff._alive(None)
