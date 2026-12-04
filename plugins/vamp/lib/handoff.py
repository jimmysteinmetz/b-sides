"""Cards for Claude Code sessions in cmux that are waiting on the owner. No terminal I/O.

A session's live ~/.claude/sessions/<pid>.json gives its status: "waiting" means a permission,
question or plan prompt is up ("asked"); cmux's Feed also counts as "asked" while a prompt is
still pending there. "idle" means the turn finished, and it is in the queue ("done") only until
the owner has looked at that tab, which cmux records as the tab's notification being read.

Each card also carries how long the owner's part should take (the block's "Time:" line, or a
default for a prompt), the client the session is working for, taken from its directory, and
a deadline when the owner stated one (the block's "Due:" line).
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal

from lib import cmux

CLAUDE_DIR = Path.home() / ".claude"
CLIENTS_DIR = Path.home() / "projects" / "clients"  # one folder per client
MARKER = "-- handoff --"
_FIELD = re.compile(r"^(goal|check|needs|time|due)(?: you)?\s*:\s*(.*)$", re.IGNORECASE)
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_MINUTES = re.compile(r"~?\s*(\d+)\s*(m|h)", re.IGNORECASE)
# Owner minutes to answer a prompt, by the tool that raised it; anything else is a permission.
ASK_MINUTES = {"AskUserQuestion": 2, "ExitPlanMode": 10}
_TITLE_GLYPH = re.compile(r"^[✳◐◑>*]\s+")  # Claude's idle/spinner prefix on tab titles

State = Literal["asked", "done", "working"]  # "working" only appears in the close-out


@dataclass(frozen=True)
class Handoff:
    goal: str | None = None
    check: str | None = None
    needs: str | None = None
    time: str | None = None
    due: str | None = None


@dataclass(frozen=True)
class Card:
    title: str
    state: State
    since: datetime
    workspace_ref: str
    surface_ref: str
    session_id: str
    goal: str | None = None
    check: str | None = None
    needs: str | None = None
    last_line: str | None = None  # opening line of the final message when it has no block
    minutes: int | None = None  # the owner's hands-on time for the next step, if estimated
    client: str | None = None  # client folder the session runs in; None for internal work
    due: date | None = None  # deadline the owner stated in the session, if any
    cwd: str | None = None  # where the session runs, so it can be resumed in place


@dataclass(frozen=True)
class TranscriptTail:
    final_text: str | None = None
    final_at: datetime | None = None
    handoff: Handoff | None = None  # most recent block in any assistant message
    pending_tool: str | None = None
    pending_input: dict[str, Any] | None = None
    pending_at: datetime | None = None


def parse_handoff(text: str) -> Handoff | None:
    """Parse the last handoff block in a message, or None if there is none."""
    lines = text.splitlines()
    starts = [i for i, line in enumerate(lines) if line.strip() == MARKER]
    if not starts:
        return None
    fields: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in lines[starts[-1] + 1 :]:
        stripped = line.strip()
        if not stripped or stripped.startswith("```"):
            current = None
            continue
        match = _FIELD.match(stripped)
        if match:
            current = fields.setdefault(match.group(1).lower(), [])
            current.append(match.group(2).strip())
        elif current is not None:
            current.append(stripped)
    if not fields:
        return None

    def value(key: str) -> str | None:
        return " ".join(part for part in fields.get(key, []) if part) or None

    return Handoff(
        goal=value("goal"),
        check=value("check"),
        needs=value("needs"),
        time=value("time"),
        due=value("due"),
    )


def parse_due(text: str | None) -> date | None:
    """The first YYYY-MM-DD date in a "Due:" value."""
    match = _ISO_DATE.search(text or "")
    try:
        return date.fromisoformat(match.group()) if match else None
    except ValueError:
        return None


def parse_minutes(text: str | None) -> int | None:
    """Minutes from a "Time:" value such as "10m", "~5 min" or "1h"."""
    match = _MINUTES.match((text or "").strip())
    if not match:
        return None
    return int(match.group(1)) * (60 if match.group(2).lower() == "h" else 1)


def client_of(cwd: str | None) -> str | None:
    """Name of the client folder a working directory sits in, if any."""
    try:
        return Path(cwd or "").relative_to(CLIENTS_DIR).parts[0]
    except (ValueError, IndexError):
        return None


def _timestamp(entry: dict[str, Any]) -> datetime | None:
    try:
        return datetime.fromisoformat(entry["timestamp"])
    except (KeyError, TypeError, ValueError):
        return None


def read_transcript(path: Path) -> TranscriptTail:
    """Walk a transcript backwards for the final message, the latest block and any open ask."""
    final_text: str | None = None
    final_at: datetime | None = None
    pending: dict[str, Any] | None = None
    pending_at: datetime | None = None
    tool_seen = False
    answered: set[str] = set()
    handoff: Handoff | None = None
    for raw in reversed(path.read_bytes().splitlines()):
        if b'"assistant"' not in raw and b'"tool_result"' not in raw:
            continue
        try:
            entry = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if entry.get("isSidechain") or entry.get("type") not in ("assistant", "user"):
            continue
        content = (entry.get("message") or {}).get("content")
        if not isinstance(content, list):
            continue
        for block in reversed(content):
            kind = block.get("type")
            if kind == "tool_result":
                answered.add(block.get("tool_use_id"))
            elif entry["type"] != "assistant":
                continue
            elif kind == "tool_use" and not tool_seen:
                tool_seen = True
                if block.get("id") not in answered:
                    pending, pending_at = block, _timestamp(entry)
            elif kind == "text":
                text = block.get("text") or ""
                if final_text is None:
                    final_text, final_at = text, _timestamp(entry)
                handoff = parse_handoff(text)
                if handoff:
                    break
        if handoff:
            break
    return TranscriptTail(
        final_text=final_text,
        final_at=final_at,
        handoff=handoff,
        pending_tool=pending.get("name") if pending else None,
        pending_input=pending.get("input") if pending else None,
        pending_at=pending_at,
    )


def describe_ask(tool: str, tool_input: dict[str, Any] | None) -> str:
    """One line saying what a blocked tool call needs from the owner."""
    tool_input = tool_input or {}
    if tool == "AskUserQuestion":
        questions = tool_input.get("questions") or [{}]
        return questions[0].get("question") or "answer a question"
    if tool == "ExitPlanMode":
        return "approve the plan"
    detail = (
        tool_input.get("description")
        or tool_input.get("file_path")
        or str(tool_input.get("command") or "").strip().split("\n")[0]
    )
    if tool in ("Agent", "Task"):
        return f"a subagent is waiting on you: {detail}" if detail else "a subagent is waiting"
    return f"allow {tool}: {detail}" if detail else f"allow {tool}"


def clean_title(title: str) -> str:
    return _TITLE_GLYPH.sub("", title).strip()


def first_line(text: str | None) -> str | None:
    return next((line.strip() for line in (text or "").splitlines() if line.strip()), None)


def order_cards(cards: list[Card]) -> list[Card]:
    """Asked before done; within each: soonest deadline, client before internal, oldest wait."""
    return sorted(
        cards,
        key=lambda card: (
            card.state != "asked",
            card.due or date.max,
            card.client is None,
            card.since,
        ),
    )


def format_age(since: datetime, now: datetime) -> str:
    minutes = max(0, int((now - since).total_seconds() // 60))
    if minutes < 60:
        return f"{minutes}m"
    if minutes < 24 * 60:
        return f"{minutes // 60}h"
    return f"{minutes // (24 * 60)}d"


def _alive(pid: Any) -> bool:
    if not isinstance(pid, int):
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def live_sessions(claude_dir: Path = CLAUDE_DIR) -> dict[str, dict[str, Any]]:
    """Session records of running Claude Code processes, keyed by session id."""
    sessions: dict[str, dict[str, Any]] = {}
    for path in (claude_dir / "sessions").glob("*.json"):
        try:
            data = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("sessionId") and _alive(data.get("pid")):
            sessions[data["sessionId"]] = data
    return sessions


def find_transcript(session_id: str, claude_dir: Path = CLAUDE_DIR) -> Path | None:
    return next((claude_dir / "projects").glob(f"*/{session_id}.jsonl"), None)


def build_card(
    surface: cmux.ClaudeSurface, session: dict[str, Any], state: State, tail: TranscriptTail
) -> Card:
    status_at = datetime.fromtimestamp(session.get("statusUpdatedAt", 0) / 1000, UTC)
    # The goal and the deadline outlive the turn that set them.
    goal = tail.handoff.goal if tail.handoff else None
    due = parse_due(tail.handoff.due) if tail.handoff else None
    check = needs = last_line = minutes = None
    if state == "asked":
        since = tail.pending_at or status_at
        minutes = ASK_MINUTES.get(tail.pending_tool or "", 1)
        if tail.pending_tool:
            needs = describe_ask(tail.pending_tool, tail.pending_input)
        else:
            needs = session.get("waitingFor") or "answer the prompt in the session"
    else:
        since = tail.final_at or status_at
        block = parse_handoff(tail.final_text or "")
        if block:
            goal, check, needs = block.goal or goal, block.check, block.needs
            minutes = parse_minutes(block.time)
        else:
            last_line = first_line(tail.final_text)
    return Card(
        title=clean_title(surface.title)
        or session.get("name")
        or Path(session.get("cwd", "")).name,
        state=state,
        since=since,
        workspace_ref=surface.workspace_ref,
        surface_ref=surface.surface_ref,
        session_id=surface.session_id,
        goal=goal,
        check=check,
        needs=needs,
        last_line=last_line,
        minutes=minutes,
        client=client_of(session.get("cwd")),
        due=due,
        cwd=session.get("cwd"),
    )


def load_queue(claude_dir: Path = CLAUDE_DIR) -> list[Card]:
    """Ordered cards for every cmux-hosted Claude session waiting on the owner.

    Raises cmux.CmuxError when cmux is missing or not running.
    """
    return load_sessions(claude_dir)[0]


def load_sessions(claude_dir: Path = CLAUDE_DIR) -> tuple[list[Card], list[cmux.ClaudeSurface]]:
    """The queue as `load_queue` gives it, plus the tabs whose session is working right now.

    A working session needs nothing from the owner; it is listed so a display can show it.
    """
    surfaces = [s for ref in cmux.workspace_refs() for s in cmux.claude_surfaces(ref)]
    sessions = live_sessions(claude_dir)
    busy = [s for s in surfaces if sessions.get(s.session_id, {}).get("status") == "busy"]
    asking = cmux.pending_ask_sessions() if busy else set()
    flagged = cmux.flagged_surfaces()
    cards, working = [], []
    for surface in surfaces:
        session = sessions.get(surface.session_id)
        if session is None:
            continue
        status = session.get("status")
        if status == "waiting" or surface.session_id in asking:
            state: State = "asked"
        elif status == "busy":
            working.append(surface)
            continue
        # Not only "idle": a session whose turn ended with a shell still open reports "shell".
        elif surface.surface_ref in flagged:
            state = "done"
        else:
            continue
        transcript = find_transcript(surface.session_id, claude_dir)
        if transcript is None:  # never prompted: nothing to hand off
            continue
        cards.append(build_card(surface, session, state, read_transcript(transcript)))
    return order_cards(cards), working


def open_tabs() -> dict[str, cmux.ClaudeSurface]:
    """The cmux tab of every Claude session open in one, by session id; none when cmux is down."""
    try:
        return {s.session_id: s for ref in cmux.workspace_refs() for s in cmux.claude_surfaces(ref)}
    except cmux.CmuxError:
        return {}


def load_open(claude_dir: Path = CLAUDE_DIR) -> list[Card]:
    """A card for every running Claude session that has been prompted, waiting or not, for the
    end-of-day close-out. Tab titles come from cmux while it answers; sessions outside it, or
    all of them when cmux is down, are named by the session itself.
    """
    tabs = open_tabs()
    cards = []
    for session_id, session in live_sessions(claude_dir).items():
        transcript = find_transcript(session_id, claude_dir)
        if transcript is None:
            continue
        status = session.get("status")
        state: State = "asked" if status == "waiting" else "working" if status == "busy" else "done"
        tab = tabs.get(session_id) or cmux.ClaudeSurface("", "", "", session_id)
        cards.append(build_card(tab, session, state, read_transcript(transcript)))
    return order_cards(cards)
