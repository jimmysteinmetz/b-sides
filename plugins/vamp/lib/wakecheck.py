"""Wake checks (plan decision P9): a headless Claude run reads the threads that parked items
wait on and says which moved the way an item was waiting for. Weekdays 7:00-19:00 only:
Opus at 7:00, 12:00 and 19:00 reviews every watched item in full (it may raise an FYI that
in fact needs Jimmy, and refresh tiers); Haiku every 15 minutes between looks only for news.

The run has read-only connector calls and answers in JSON. This module checks that answer
and writes it, so the model never changes anything itself. Each thread's newest message is
kept on the item as `seen`, and a wake needs a thread whose newest message changed, so the
same news worded differently does not replay the alligator every 15 minutes.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import datetime, time
from pathlib import Path
from typing import Any

from lib import park

CHECKS_LOG = Path.home() / ".busybar" / "checks.jsonl"  # one line per run: what it did and cost
OPUS_AT = (7, 12, 19)
HOURS = (time(7), time(19, 15))  # a 19:00 run that launchd starts a little late still counts
# shortcut: pr: links point at a self-hosted PR server, which no connector reads; upgrade if a
# wait on a PR is missed (its Jira ticket usually moves with it).
WATCHED = ("gmail:", "slack:", "jira:")
# The read-only calls a check may make; shown to Jimmy before first use (2026-12-03).
CHECK_TOOLS = (
    "mcp__claude_ai_Gmail__get_thread",
    "mcp__claude_ai_Gmail__get_message",
    "mcp__claude_ai_Slack__slack_read_thread",
    "mcp__claude_ai_Atlassian_MCP__getAccessibleAtlassianResources",
    "mcp__claude_ai_Atlassian_MCP__getJiraIssue",
    "mcp__claude_ai_Atlassian_MCP__listJiraIssueComments",
)
BUDGET_USD = {"haiku": 0.5, "opus": 3.0}  # a runaway guard for an unattended job, not a target
OUTCOMES_SHOWN = 30

SCHEMA = {
    "type": "object",
    "required": ["items", "unreadable"],
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["id", "seen"],
                "properties": {
                    "id": {"type": "string"},
                    "seen": {"type": "object", "additionalProperties": {"type": "string"}},
                    "wake": {
                        "type": "object",
                        "required": ["trigger", "why", "thread"],
                        "properties": {
                            "trigger": {"enum": list(park.TRIGGERS)},
                            "why": {"type": "string"},
                            "from": {"type": "string"},
                            "thread": {"type": "string"},
                        },
                    },
                    "tier": {
                        "type": "object",
                        "required": ["tier"],
                        "properties": {
                            "tier": {"enum": list(park.TIERS)},
                            "fact": {"type": "string"},
                        },
                    },
                },
            },
        },
        "unreadable": {"type": "array", "items": {"type": "string"}},
    },
}


class CheckError(RuntimeError):
    pass


def threads(item: dict[str, Any]) -> list[str]:
    """The item's threads a check can read."""
    return [t for t in item.get("threads") or [] if t.startswith(WATCHED)]


def watched(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [i for i in items if threads(i)]


def due_model(now: datetime, last_opus: datetime | None) -> str | None:
    """Which model this run uses, or None outside weekdays 7:00-19:00. Opus when one of its
    hours has passed since it last ran, so a Mac asleep at 7:00 still gets it on waking."""
    if now.weekday() >= 5 or not HOURS[0] <= now.time() < HOURS[1]:
        return None
    hour = max(h for h in OPUS_AT if h <= now.hour)
    slot = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    return "opus" if last_opus is None or last_opus < slot else "haiku"


def last_opus(log: Path | None = None) -> datetime | None:
    """When the last Opus check that worked ran."""
    try:
        lines = (log or CHECKS_LOG).read_text().splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        entry = json.loads(line)
        # A purge's runs (`kind`) are Opus too, but are not the scheduled review.
        if entry.get("model") == "opus" and not entry.get("error") and not entry.get("kind"):
            return datetime.fromisoformat(entry["at"])
    return None


def _how(ref: str) -> str:
    """The call that reads a thread, and the marker that stands for its newest message."""
    kind, _, rest = ref.partition(":")
    if kind == "gmail":
        # A long thread quotes itself in every message (one of 38 ran to 56,000 characters on
        # 2026-12-03, past the tool output limit), so new messages are read by their snippet,
        # which is the new text at the top.
        return (
            f"get_thread threadId={rest} messageFormat=METADATA_ONLY; marker: the newest message's "
            "id. To read what is new, get_message messageFormat=MINIMAL for the messages after "
            "seen (the newest three not from Jimmy at most); PLAIN_TEXT only when a snippet stops "
            "before what matters. Never read the whole thread as text."
        )
    if kind == "jira":
        return (
            f"getJiraIssue issueIdOrKey={rest}; marker: '<status>/<comment count>'. Read "
            "listJiraIssueComments only when that differs from seen, or seen is null."
        )
    found = re.search(r"/archives/([A-Z0-9]+)/p(\d{10})(\d{6})", rest)
    parent = re.search(r"thread_ts=(\d+\.\d+)", rest)
    if not found:
        return f"a Slack link that cannot be read as a thread: {rest}. List it in unreadable."
    ts = parent.group(1) if parent else f"{found.group(2)}.{found.group(3)}"
    return (
        f"slack_read_thread channel_id={found.group(1)} message_ts={ts} response_format=concise, "
        "oldest=<seen> when seen is set; marker: the newest message's ts."
    )


def prompt(items: list[dict[str, Any]], full: bool, outcomes: list[dict[str, Any]]) -> str:
    """What a check is told: the rules, the watched items with their threads and markers, and
    how Jimmy handled recent wakes, as examples to judge by."""
    listed = []
    for item in watched(items):
        seen = item.get("seen") or {}
        entry = {
            "id": item["id"],
            "line": item["line"],
            "waits_for": item.get("wake"),
            "tier": item["tier"],
            "fact": item.get("fact"),
            "due": item.get("due"),
            "parked": item["created"],
            "woke": item.get("woke") and {k: item["woke"].get(k) for k in ("trigger", "why")},
            "threads": [{"ref": t, "seen": seen.get(t), "read": _how(t)} for t in threads(item)],
        }
        if full:
            entry["brief"] = item.get("brief")
        listed.append(entry)
    handled = "\n".join(
        f"- {o['outcome']}: {o.get('trigger')} from {o.get('from', '?')}: {o.get('why')}"
        for o in outcomes
    )
    review = (
        "This is the full review. Read every thread, changed or not (for Gmail, the newest "
        "three messages not from Jimmy). If an item's woke is an "
        "fyi, or it has none, and the threads show it does need him (reply, only-you or "
        "blocked), give that wake. Also judge each item's tier against what the threads say "
        "now and give `tier` only when it should change: soon needs a stated fact (someone "
        "waiting, a date, a client commitment); week is the default."
        if full
        else "Only news matters in this run: skip a thread whose marker equals seen."
    )
    return f"""Step 1, before anything else: call ToolSearch with the query
"select:{",".join(CHECK_TOOLS)}". The tools that read Gmail, Slack and Jira load only that way;
until then you cannot see them, which does not mean they are missing.

You are the wake check for Jimmy Steinmetz's park list: sessions and tasks he set aside, each
waiting for something on a thread. Nobody can answer questions in this run. You may only read;
answer in the JSON asked for.

Read each item's threads with the call given (for Jira, get the cloudId once with
getAccessibleAtlassianResources). Report in `seen` the marker of every thread you read. A
thread goes in `unreadable` only after a call to read it failed.

Give `wake` only when something on a thread that is newer than its seen marker (or, when seen
is null, newer than when the item was parked) is what the item waits for, or needs him. News
is a new message, a new comment or a status change; an edit to other fields is not. Messages
Jimmy sent himself never wake. Triggers:
- reply: the reply or event in `waits_for` has come
- only-you: something now needs Jimmy and nobody else can do it
- blocked: someone on his team is blocked waiting on him
- fyi: the thread moved and is worth knowing, but needs nothing from him
reply, only-you and blocked put an alligator on his desk display with a sound, so they must
be rare: when in doubt, fyi. `why` is one line under 80 characters: what came in and what it
needs. `from` is who sent it; `thread` is the thread's ref. Quote nothing else from a message.

{review}

How Jimmy handled recent wakes (opened: it mattered; dismissed or ignored: it should have been
quieter or not raised):
{handled or "- none yet"}

Items:
{json.dumps(listed, indent=1)}
"""


def command(
    text: str,
    model: str,
    tools: tuple[str, ...] = CHECK_TOOLS,
    schema: dict[str, Any] = SCHEMA,
    budget: float | None = None,
    builtin: str = "ToolSearch",
    deny: tuple[str, ...] = (),
) -> list[str]:
    """The headless run: no settings files, only the `builtin` tools, and only `tools`
    allowed (the read-only connector calls, for a check); anything else is refused without
    asking, and `deny` is refused even where `tools` would allow it."""
    return [
        "claude",
        "-p",
        text,
        "--model",
        model,
        "--no-session-persistence",
        "--restricted",
        "--tools",
        builtin,
        "--permission-mode",
        "dontAsk",
        "--allowedTools",
        ",".join(tools),
        "--output-format",
        "json",
        "--json-schema",
        json.dumps(schema),
        "--max-budget-usd",
        str(budget or BUDGET_USD[model]),
    ] + (["--disallowedTools", ",".join(deny)] if deny else [])


def run(text: str, model: str) -> dict[str, Any]:
    """Run a check; its answer plus cost. Raises CheckError when there is no usable answer.
    A run that read no thread goes once more before it counts as failed, so a blind answer is
    never taken for "nothing new"."""
    spent = 0.0
    for _ in range(2):
        out = run_once(command(text, model))
        spent += out.get("total_cost_usd") or 0
        answer = out["structured_output"]
        if any(i.get("seen") for i in answer.get("items") or []):
            return out | {"total_cost_usd": spent}
    unread = ", ".join(answer.get("unreadable") or []) or "none named"
    raise CheckError(f"the check read no thread (unreadable: {unread})")


# The connectors attach in the background, and a run that starts before they do often answers
# without reading (2 of 6 Haiku runs read on 2026-12-03; 8 of 8 when it waits). The other keeps
# cmux's claude wrapper, if it is on PATH, off his tabs.
ENV = {"MCP_CONNECTION_NONBLOCKING": "false", "CMUX_CLAUDE_HOOKS_DISABLED": "1"}


def run_once(argv: list[str]) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=900,
            cwd=Path.home() / ".busybar",
            env=os.environ | ENV,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CheckError(f"the check did not run: {exc}") from exc
    return answer(proc.stdout, proc.stderr)


def answer(stdout: str, stderr: str = "") -> dict[str, Any]:
    """A headless run's output, or CheckError when it holds no usable answer."""
    try:
        out = json.loads(stdout)
    except ValueError as exc:
        raise CheckError(f"the check did not run: {exc}") from exc
    if out.get("is_error") or not isinstance(out.get("structured_output"), dict):
        raise CheckError(str(out.get("result") or out.get("subtype") or stderr)[:300])
    return out


def _cleared(item_id: str, ref: str, mark: str, log: Path) -> bool:
    """Whether Jimmy already dealt with a wake for this message (opened, dismissed, ignored)."""
    try:
        lines = log.read_text().splitlines()
    except OSError:
        return False
    return any(
        (e.get("item"), e.get("thread"), e.get("mark")) == (item_id, ref, mark)
        for e in map(json.loads, lines)
    )


def decide(
    items: list[dict[str, Any]], answer: dict[str, Any], full: bool, log: Path | None = None
) -> list[dict[str, Any]]:
    """What a check's answer changes, item by item, after checking it: markers only for the
    item's own threads, a wake only on news (or, in the full review, a raise for a message he
    has not dealt with), and a soon tier only with its fact."""
    by_id = {i["id"]: i for i in items}
    changes = []
    for got in answer.get("items") or []:
        item = by_id.get(got.get("id")) if isinstance(got, dict) else None
        refs = threads(item) if item else []
        if not refs:
            continue
        seen = item.get("seen") or {}
        marks = {r: str(m) for r, m in (got.get("seen") or {}).items() if r in refs and m}
        change: dict[str, Any] = {"id": item["id"]}
        if moved := {r: m for r, m in marks.items() if seen.get(r) != m}:
            change["seen"] = moved
        wake = got.get("wake") or {}
        ref, trigger, why = wake.get("thread"), wake.get("trigger"), str(wake.get("why") or "")
        if trigger in park.TRIGGERS and ref in marks and why.strip():
            raised = (
                full
                and trigger in park.GATOR_TRIGGERS
                and not park.gator_up(item)
                and not _cleared(item["id"], ref, marks[ref], log or park.WAKE_LOG)
            )
            if ref in moved or raised:
                change["wake"] = {
                    "trigger": trigger,
                    "why": why.strip(),
                    "from": wake.get("from") or None,
                    "thread": ref,
                    "mark": marks[ref],
                }
        tier = got.get("tier") or {}
        if (
            full
            and tier.get("tier") in park.TIERS
            and tier["tier"] != item["tier"]
            and (tier["tier"] != "soon" or tier.get("fact"))
        ):
            change["tier"] = {"tier": tier["tier"], "fact": tier.get("fact") or item.get("fact")}
        if len(change) > 1:
            changes.append(change)
    return changes


def apply(changes: list[dict[str, Any]], now: datetime, folder: Path | None = None) -> list[str]:
    """Write the changes, each over a fresh read so a park or purge meanwhile keeps its change.
    Returns a line for each wake and tier change."""
    folder = folder or park.FOLDER
    said = []
    for change in changes:
        path = folder / f"{change['id']}.json"
        try:
            item = json.loads(path.read_text())
        except (OSError, ValueError):
            continue  # done or dropped while the check ran
        item["seen"] = (item.get("seen") or {}) | change.get("seen", {})
        if tier := change.get("tier"):
            said.append(f"{item['id']}: {item['tier']} -> {tier['tier']} ({tier['fact']})")
            item |= tier
        w = change.get("wake")
        if w and park.wake(
            item, w["trigger"], w["why"], now, w["from"], w["thread"], folder, w["mark"]
        ):
            said.append(f"{item['id']}: woke ({w['trigger']}) {w['why']}")
        else:
            park.save(item, folder)
    return said


def recent_outcomes(log: Path | None = None) -> list[dict[str, Any]]:
    try:
        lines = (log or park.WAKE_LOG).read_text().splitlines()
    except OSError:
        return []
    return [json.loads(line) for line in lines[-OUTCOMES_SHOWN:]]


def record(entry: dict[str, Any], log: Path | None = None) -> None:
    log = log or CHECKS_LOG
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a") as out:
        out.write(json.dumps(entry) + "\n")
