"""The park list: what `/park` moves out of a session, kept on this machine until dealt with.

One JSON file per item in ~/.busybar/park/, so parks running side by side never collide. An
item is a parked session: a pointer back to it, what would bring it back, its loose ends
(`open`) and a restart brief that outlives the transcript. A task is an item of its own only
when Jimmy said he would pick it up separately. Each carries a tier, and Soon also carries the
fact that earns it, so urgency rests on facts, never on a rating.

`facts` reads a transcript mechanically: the files a session wrote and the things it changed
elsewhere, kept apart from what it only read. That split is what lets the finder tell the
session that built something from the ones that only asked about it.
"""

from __future__ import annotations

import itertools
import json
import math
import os
import random
import re
import subprocess
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from lib.handoff import CLAUDE_DIR, client_of, find_transcript, parse_handoff

FOLDER = Path.home() / ".busybar" / "park"
GOALS_FILE = Path.home() / ".busybar" / "project-goals.json"
BOARDS_FILE = Path.home() / ".busybar" / "project-boards.json"
SITES_FILE = Path.home() / ".busybar" / "jira-sites.json"  # Jira project key -> its site
TIERS = ("soon", "week", "someday")
TITLE_MAX = 40  # a parked session's topic, heading its group in `park list`
LINE_MAX = 80  # a line is a title to scan in `park list`; the rest goes in detail or the brief
# Built-in tools that write a file, and the input naming it.
WRITE_TOOLS = {
    "Write": "file_path",
    "Edit": "file_path",
    "MultiEdit": "file_path",
    "NotebookEdit": "notebook_path",
}
# A connector call whose name says it changes something; the rest are reads.
_CHANGES = re.compile(r"create|update|send|reply|forward|add|edit|schedule|transition|publish|move")
# The inputs worth keeping from such a call: who, what, and where, never bodies.
_KEEP = re.compile(
    r"^(to|cc|subject|title|summary|projectKey|issueIdOrKey|issueKey|issue_key|"
    r"channel\w*|thread\w*|fileId|documentId|spreadsheetId|replyToMessageId|url)$"
)
_JIRA_KEY = re.compile(r"\b[A-Z][A-Z0-9]+-\d+\b")
_SHIPPED = re.compile(r"\b(git commit|git push|gh pr create|gh pr merge)\b")
# Item names, short to type (`park show zeller`): IU men's basketball players, mostly since
# 2008, then the greats before that. tjd is Trayce Jackson-Davis.
NAMES = tuple(
    """jones pritchard hulls watford creek elston roth sheehey oladipo zeller ferrell abell
    hollowell vonleh jurkin williams robinson holt hartman zeisloft bielfeldt etherington
    blackmon johnson bryant anunoby morgan davis mcroberts green newkirk mcswain durham smith
    thompson langford phinisee hunter anderson brunk tjd franklin geronimo lander leal
    galloway stewart kopp bates durr reneau banks gunn duncomb mgbako ware cupps newton rice
    ballo goode tucker hatton devries
    thomas alford cheaney may benson buckner woodson wittman smart bailey henderson garrett
    bellamy mcginnis vanarsdale schlundt mccracken leonard wilkerson abernethy tolbert turner
    graham evans jeffries guyton fife coverdale haston gordon white rayl dees downing""".split()
)


class ParkError(ValueError):
    """A park record the skill sent is incomplete or malformed."""


def _name(taken: set[str]) -> str:
    """A name no item on the list has; otter2, otter3 and so on once every animal is in use."""
    for n in itertools.count(1):
        free = [name + (str(n) if n > 1 else "") for name in NAMES]
        if free := [name for name in free if name not in taken]:
            return random.choice(free)
    raise AssertionError("unreachable")


def own_session() -> str | None:
    """The id of the Claude session this process runs under, if any."""
    return os.environ.get("CLAUDE_CODE_SESSION_ID")


def _short(tool: str) -> str:
    return tool.split("__")[-1] if tool.startswith("mcp__") else tool


def _project(cwd: str | None) -> str | None:
    """The client folder for client work, else the git repo's name, else the folder's."""
    if not cwd:
        return None
    if client := client_of(cwd):
        return client
    try:
        top = subprocess.run(
            ["git", "-C", cwd, "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        ).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        top = ""
    return Path(top or cwd).name


def facts(session_id: str, claude_dir: Path = CLAUDE_DIR) -> dict[str, Any]:
    """What a session's transcript shows, read without a model: where it ran, its goals, what
    it wrote and changed, what it only read, and generated tags."""
    path = find_transcript(session_id, claude_dir)
    if path is None:
        raise ParkError(f"no transcript for session {session_id}")
    cwd = last_active = None
    goals: list[str] = []
    needs = None
    wrote: list[str] = []
    changed: list[dict[str, Any]] = []
    shipped: list[str] = []
    jira_changed: list[str] = []
    jira_read: list[str] = []
    for raw in path.read_bytes().splitlines():
        try:
            entry = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if entry.get("isSidechain"):
            continue
        cwd = entry.get("cwd") or cwd
        last_active = entry.get("timestamp") or last_active
        content = (entry.get("message") or {}).get("content")
        if entry.get("type") != "assistant" or not isinstance(content, list):
            continue
        for block in content:
            if block.get("type") == "text":
                block_handoff = parse_handoff(block.get("text") or "")
                if block_handoff and block_handoff.goal and block_handoff.goal not in goals:
                    goals.append(block_handoff.goal)
                if block_handoff and block_handoff.needs:
                    needs = block_handoff.needs
                continue
            if block.get("type") != "tool_use":
                continue
            name, args = block.get("name") or "", block.get("input") or {}
            if name in WRITE_TOOLS:
                if (file := args.get(WRITE_TOOLS[name])) and file not in wrote:
                    wrote.append(file)
            elif name == "Bash":
                line = str(args.get("command") or "").strip().split("\n")[0]
                if (hit := _SHIPPED.search(line)) and line[hit.start() :][:120] not in shipped:
                    shipped.append(line[hit.start() :][:120])  # from the git part, past any cd
            elif name.startswith("mcp__"):
                writes = bool(_CHANGES.search(_short(name).lower()))
                if "jira" in name.lower() or "atlassian" in name.lower():
                    keys = _JIRA_KEY.findall(json.dumps(args))
                    target = jira_changed if writes else jira_read
                    target.extend(k for k in keys if k not in target)
                if writes:
                    kept = {
                        k: str(v)[:120]
                        for k, v in args.items()
                        if _KEEP.match(k) and isinstance(v, str | int | list) and v
                    }
                    changed.append({"tool": _short(name), **kept})
    jira_read = [k for k in jira_read if k not in jira_changed]
    project = _project(cwd)
    kinds = sorted({Path(f).suffix.lstrip(".") for f in wrote if Path(f).suffix})
    people = sorted(
        {addr.split("@")[0].lower() for c in changed for addr in _addresses(c.get("to"))}
    )
    tags = [t for t in (client_of(cwd), project) if t]
    tags += [k for k in jira_changed + jira_read if k not in tags]
    tags += [f"wrote:{k}" for k in kinds] + people
    return {
        "session": session_id,
        "cwd": cwd,
        "client": client_of(cwd),
        "project": project,
        "last_active": last_active,
        "goals": goals,
        "needs": needs,
        "wrote": wrote,
        "changed": changed,
        "shipped": shipped,
        "jira_changed": jira_changed,
        "jira_read": jira_read,
        "tags": list(dict.fromkeys(tags)),
    }


def _addresses(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(v) for v in value]
    return re.findall(r"[\w.+-]+@[\w.-]+", str(value or ""))


def _tier(item: dict[str, Any], where: str) -> None:
    if item.get("tier") not in TIERS:
        raise ParkError(f"{where}: tier must be one of {', '.join(TIERS)}")
    if item["tier"] == "soon" and not item.get("fact"):
        raise ParkError(f"{where}: a soon item needs the fact that makes it urgent")
    if item.get("due"):
        try:
            date.fromisoformat(item["due"])
        except (TypeError, ValueError):
            raise ParkError(f"{where}: due must be YYYY-MM-DD") from None
    line = str(item.get("line") or "").strip()
    if not line:
        raise ParkError(f"{where}: line is empty")
    if len(line) > LINE_MAX:
        rest = "the brief" if where == "session" else "detail"
        raise ParkError(
            f"{where}: line is {len(line)} characters; keep it to {LINE_MAX} and move the rest"
            f" to {rest}"
        )


def _own_tags(item: dict[str, Any]) -> list[str]:
    return ["#" + str(t).lstrip("#").strip().lower() for t in item.get("tags") or [] if t]


def record(
    payload: dict[str, Any], found: dict[str, Any], now: datetime, folder: Path = FOLDER
) -> list[dict[str, Any]]:
    """Check a park record from the skill and write its items. Parking a session again
    replaces its earlier session item, loose ends included; tasks are added, each only with
    `asked`, Jimmy's words setting it aside, so the list stays one row per session (his ask,
    2026-12-22: 21 sessions had made 116 tasks). Returns the items written.

    `payload` is {"session": {...} or null, "tasks": [...]}; `found` is `facts()` for the
    session, which supplies everything read from the transcript.
    """
    parked = payload.get("session")
    tasks = payload.get("tasks") or []
    if parked is None and not tasks:
        raise ParkError("nothing to park: no session and no tasks")
    if parked is not None:
        _tier(parked, "session")
        if not str(parked.get("brief") or "").strip():
            raise ParkError("session: a parked session needs its restart brief")
        title = str(parked.get("title") or "").strip()
        if not title or len(title) > TITLE_MAX:
            raise ParkError(
                f"session: a parked session needs a title of {TITLE_MAX} characters or fewer"
            )
    for n, task in enumerate(tasks, 1):
        _tier(task, f"task {n}")
        if not str(task.get("asked") or "").strip():
            raise ParkError(
                f"task {n}: a task needs `asked`, Jimmy's own words saying he will pick it up"
                " separately; without them, put it in the session's `open` list"
            )
    common = {
        "session": found["session"],
        "cwd": found["cwd"],
        "client": found["client"],
        "project": found["project"],
        "created": now.isoformat(timespec="seconds"),
        "purges": 0,
    }
    existing = load(folder)
    old = next(
        (i for i in existing if i["kind"] == "session" and i["session"] == found["session"]), None
    )
    taken = {i["id"] for i in existing}
    items = []
    if parked is not None:
        items.append(
            {
                "id": old["id"] if old else _name(taken),
                "kind": "session",
                "title": parked["title"].strip(),
                "line": parked["line"].strip(),
                "tier": parked["tier"],
                "fact": parked.get("fact"),
                "due": parked.get("due"),
                "tags": list(dict.fromkeys(found["tags"] + _own_tags(parked))),
                "wake": parked.get("wake"),
                "threads": [str(t) for t in parked.get("threads") or []],
                "open": [str(o).strip() for o in parked.get("open") or [] if str(o).strip()],
                "brief": parked["brief"].strip(),
                "last_active": found["last_active"],
                "artifacts": {
                    k: found[k]
                    for k in ("wrote", "changed", "shipped", "jira_changed", "jira_read")
                },
                # Where he put its row on the page, and what he marked it for today.
                **{k: old[k] for k in ("place", "today") if old and k in old},
                **common,
            }
        )
    # Tasks carry their session's title, so they stay in its group after the session is done.
    title = parked["title"].strip() if parked is not None else old and old.get("title")
    for task in tasks:
        generated = [t for t in (found["client"], found["project"]) if t]
        taken |= {i["id"] for i in items}
        items.append(
            {
                "id": _name(taken),
                "kind": "task",
                "title": title,
                "line": task["line"].strip(),
                "detail": str(task.get("detail") or "").strip() or None,
                "asked": task["asked"].strip(),
                "tier": task["tier"],
                "fact": task.get("fact"),
                "due": task.get("due"),
                "tags": list(dict.fromkeys(generated + _own_tags(task))),
                **common,
            }
        )
    folder.mkdir(parents=True, exist_ok=True)
    if parked is not None and old:
        (folder / f"{old['id']}.json").unlink(missing_ok=True)
    if parked is not None:  # parking an archived session again replaces it, as on the list
        for shelved in load(folder / ARCHIVE):
            if shelved["kind"] == "session" and shelved["session"] == found["session"]:
                (folder / ARCHIVE / f"{shelved['id']}.json").unlink(missing_ok=True)
    for item in items:
        save(item, folder)
    return items


def load(folder: Path = FOLDER) -> list[dict[str, Any]]:
    """Every item on the list, oldest first; a file that will not parse is skipped."""
    items = []
    for path in folder.glob("*.json"):
        try:
            items.append(json.loads(path.read_text()))
        except (OSError, ValueError):
            continue
    return sorted(items, key=lambda item: item.get("created", ""))


def find(name: str, folder: Path = FOLDER) -> dict[str, Any] | None:
    """The item with this name, or the only one whose name starts with it."""
    items = load(folder)
    exact = [i for i in items if i["id"] == name]
    prefix = [i for i in items if i["id"].startswith(name)]
    return (exact or prefix)[0] if exact or len(prefix) == 1 else None


def save(item: dict[str, Any], folder: Path = FOLDER) -> None:
    """Write an item in one step, so a reader never meets half a file, which `load` would skip."""
    path = folder / f"{item['id']}.json"
    draft = path.with_name(f"{path.name}.{uuid4().hex}")  # not .json, so `load` passes it over
    draft.write_text(json.dumps(item, indent=2))
    os.replace(draft, path)


def close_end(
    item: dict[str, Any], text: str, how: str, now: datetime, folder: Path = FOLDER
) -> None:
    """Take a loose end off an item and note in its brief how it went: a session whose
    transcript has expired restarts from the brief alone, and would redo it otherwise."""
    item["open"].remove(text)
    note = " ".join(f"Handled since parking ({now:%Y-%m-%d}): {text}: {how}".split())
    head, mark, tail = (item.get("brief") or "").rpartition("\nOld session:")
    item["brief"] = f"{head}\n{note}{mark}{tail}" if mark else f"{tail}\n{note}"
    save(item, folder)


def reopen_end(item: dict[str, Any], text: str, at: int, folder: Path = FOLDER) -> None:
    """Undo `close_end`: the loose end goes back where it was, `at`, and its note goes."""
    line = re.escape(" ".join(text.split()))
    note = rf"\nHandled since parking \([\d-]+\): {line}: [^\n]*"
    item["brief"] = re.sub(note, "", item.get("brief") or "", count=1)
    item["open"].insert(at, text)
    save(item, folder)


def done(
    item: dict[str, Any],
    now: datetime,
    folder: Path = FOLDER,
    outcome: str = "done",
    log: Path | None = None,
) -> None:
    """Take an item off the list, keeping it in done/ with how it left (done, or dropped in
    the purge) for the outcome log. A wake still on it is logged as cleared the same way."""
    if item.get("woke"):
        _log_wake(item, outcome, now, log or WAKE_LOG)
    (folder / "done").mkdir(parents=True, exist_ok=True)
    stamp = now.strftime("%Y%m%d%H%M%S")
    closed = {**item, "outcome": outcome, "closed": now.isoformat(timespec="seconds")}
    (folder / "done" / f"{stamp}-{item['id']}.json").write_text(json.dumps(closed, indent=2))
    (folder / f"{item['id']}.json").unlink(missing_ok=True)


def split_end(
    item: dict[str, Any], text: str, now: datetime, folder: Path = FOLDER
) -> dict[str, Any]:
    """Give a loose end a row of its own at Jimmy's click, which is the word `record` wants
    before it makes a task. Soon has to be earned by a fact, and this one has none of its own,
    so a soon session's loose end starts at week. Returns the task."""
    task = {
        "id": _name({i["id"] for i in load(folder)}),
        "kind": "task",
        "title": item.get("title"),
        "line": text,
        "detail": f"Split out of: {item['line']}",
        "asked": "split it out on the vamp page",
        "tier": "week" if item["tier"] == "soon" else item["tier"],
        "fact": None,
        "due": None,
        "tags": [t for t in (item.get("client"), item.get("project")) if t],
        **{k: item.get(k) for k in ("session", "cwd", "client", "project")},
        "created": now.isoformat(timespec="seconds"),
        "purges": 0,
    }
    save(task, folder)
    close_end(item, text, f"moved to its own row, {task['id']}", now, folder)
    return task


def restore(name: str, created: str, folder: Path = FOLDER) -> dict[str, Any] | None:
    """Undo `done`: put the item back on the list as it was, or None when it is not in done/.
    Names are used again, so `created` says which one; it takes a fresh name when its own is
    in use."""
    for path in sorted((folder / "done").glob("*.json"), reverse=True):
        if path.stem.partition("-")[2] != name:
            continue
        try:
            closed = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if closed.get("created") == created:
            taken = {i["id"] for i in load(folder)}
            back = {k: v for k, v in closed.items() if k not in ("outcome", "closed")}
            back["id"] = name if name not in taken else _name(taken)
            save(back, folder)
            path.unlink()
            return back
    return None


ARCHIVE = "archive"  # a folder in the list's: load() reads only the list's own files


def archive(
    item: dict[str, Any], now: datetime, folder: Path = FOLDER, log: Path | None = None
) -> str:
    """Put an item away for later: off the list, and so off the purge, the Bar and the wake
    checks, kept whole in archive/ until `unarchive`. Its name goes back to the pool and it is
    filed under a word in use neither there nor on the list, which is returned. A wake still
    on it is logged as archived. What it loses is kept as `was`, for an undo."""
    if item.get("woke"):
        _log_wake(item, "archived", now, log or WAKE_LOG)
    (folder / ARCHIVE).mkdir(parents=True, exist_ok=True)
    word = _name({i["id"] for i in load(folder) + load(folder / ARCHIVE)})
    kept = {k: v for k, v in item.items() if k != "woke"}
    kept["was"] = {k: item[k] for k in ("id", "purges", "woke") if k in item}
    save(
        kept | {"id": word, "archived": now.isoformat(timespec="seconds")}, folder=folder / ARCHIVE
    )
    (folder / f"{item['id']}.json").unlink(missing_ok=True)
    return word


def unarchive(item: dict[str, Any], folder: Path = FOLDER, undo: bool = False) -> dict[str, Any]:
    """Put an archived item back on the list, its purge count starting over. It keeps its
    archive word as its name unless an item on the list has it. With `undo` it comes back as
    it was before: its old name, purge count and wake."""
    taken = {i["id"] for i in load(folder)}
    back = {k: v for k, v in item.items() if k not in ("archived", "was")} | {"purges": 0}
    if undo:
        back |= item.get("was") or {}
    back["id"] = back["id"] if back["id"] not in taken else _name(taken)
    save(back, folder=folder)
    (folder / ARCHIVE / f"{item['id']}.json").unlink(missing_ok=True)
    return back


def parked_session(
    session_id: str, items: list[dict[str, Any]], folder: Path = FOLDER
) -> dict[str, Any] | None:
    """The parked session a task came from: on the list, else archived, else in done/ once it
    was closed."""
    for item in items:
        if item["kind"] == "session" and item["session"] == session_id:
            return item
    closed = sorted((folder / "done").glob("*.json"), reverse=True)
    for path in [*(folder / ARCHIVE).glob("*.json"), *closed]:
        try:
            closed = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if closed.get("kind") == "session" and closed.get("session") == session_id:
            return closed
    return None


# The purge (decision P8): a weekly walk of the list, cued on the Bar on Fridays.
PURGE_FILE = Path.home() / ".busybar" / "purge.json"
FLIP_AFTER = 2  # purges an item survives untouched before Enter drops it rather than keeps it


def cleanup_days(claude_dir: Path = CLAUDE_DIR) -> int:
    """How old a transcript gets before Claude Code deletes it: cleanupPeriodDays, else 30."""
    try:
        return int(json.loads((claude_dir / "settings.json").read_text())["cleanupPeriodDays"])
    except (OSError, ValueError, KeyError, TypeError):
        return 30


def expires_in(session_id: str, now: datetime, claude_dir: Path = CLAUDE_DIR) -> int | None:
    """Days until Claude Code deletes a session's transcript, counted from its last change;
    None once it is gone."""
    path = find_transcript(session_id, claude_dir)
    if path is None:
        return None
    changed = datetime.fromtimestamp(path.stat().st_mtime, UTC)
    return max(0, cleanup_days(claude_dir) - (now - changed).days)


def purge_due(now: datetime, last: datetime | None, calls_over: bool) -> bool:
    """Whether the Bar asks for the purge: Friday once the day's calls are over, and Monday
    morning when Friday's was skipped. A purge from Friday on counts for that week."""
    friday = (now - timedelta(days=(now.weekday() - 4) % 7)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    if last is not None and last >= friday:
        return False
    return (now.weekday() == 4 and calls_over) or (now.weekday() == 0 and now.hour < 12)


def last_purge(path: Path = PURGE_FILE) -> datetime | None:
    try:
        return datetime.fromisoformat(json.loads(path.read_text())["last"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def mark_purged(now: datetime, path: Path = PURGE_FILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"last": now.isoformat(timespec="seconds")}))


# Wakes (decisions P9-P12): a check found that a parked item's thread moved. The wake sits
# on the item as `woke` until Jimmy clears it; checks only add. The alligator on the Bar
# stands for the wakes that need him, the most urgent first.
WAKE_LOG = Path.home() / ".busybar" / "wakes.jsonl"  # every outcome, for the checks to learn from
GATOR_TRIGGERS = ("blocked", "only-you", "reply")  # a teammate blocked, only he can, the reply
TRIGGERS = (*GATOR_TRIGGERS, "fyi")  # an FYI is a queue card, never the alligator
REPEAT_AFTER = timedelta(minutes=10)
REPEATS = 2  # still unhandled, it comes back this many times and then stays still
STEP_DOWN_AFTER = timedelta(hours=2)  # ignored this long after it surfaced, it becomes a card


def wake(
    item: dict[str, Any],
    trigger: str,
    why: str,
    now: datetime,
    sender: str | None = None,
    thread: str | None = None,
    folder: Path = FOLDER,
    mark: str | None = None,
) -> bool:
    """Put a wake on an item; False when nothing changed. The same wake again changes nothing,
    and an FYI does not push an alligator back down. Any other wake replaces the one there,
    so its entrance plays. `mark` is the thread's newest message a wake check saw."""
    if trigger not in TRIGGERS:
        raise ParkError(f"trigger must be one of {', '.join(TRIGGERS)}, not {trigger!r}")
    old = item.get("woke")
    if old and (old["trigger"], old["why"]) == (trigger, why):
        return False
    if old and trigger == "fyi" and gator_up(item):
        return False
    new = {"at": now.isoformat(timespec="seconds"), "trigger": trigger, "why": why}
    extra = (("from", sender), ("thread", thread), ("mark", mark))
    item["woke"] = new | {k: v for k, v in extra if v}
    save(item, folder)
    return True


def gator_up(item: dict[str, Any]) -> bool:
    """Whether this item's wake has the alligator up: it needs him and has not stepped down."""
    woke = item.get("woke")
    return bool(woke) and woke["trigger"] in GATOR_TRIGGERS and not woke.get("down")


def woken(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every item with a wake on it: alligators first, then by tier, due date and age."""
    return sorted(
        (i for i in items if i.get("woke")),
        key=lambda i: (
            not gator_up(i),
            TIERS.index(i["tier"]),
            i.get("due") or "~",
            i["woke"]["at"],
        ),
    )


def gators(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The wakes the alligator stands for, the one it shows first."""
    return [i for i in woken(items) if gator_up(i)]


def gator_tick(
    items: list[dict[str, Any]],
    now: datetime,
    quiet: bool,
    folder: Path = FOLDER,
    log: Path | None = None,
) -> str | None:
    """Move the alligators on by the clock, save what changed, and say what to play: "enter"
    when a wake has not been seen yet, "return" when the one shown is still unhandled ten
    minutes after it last played (twice at most), else None. While `quiet` (a call or a focus
    countdown) nothing plays, so a new wake's entrance waits for the stretch to end."""
    for item in gators(items):
        woke = item["woke"]
        if woke.get("entered") and now - datetime.fromisoformat(woke["entered"]) >= STEP_DOWN_AFTER:
            woke["down"] = now.isoformat(timespec="seconds")
            _log_wake(item, "ignored", now, log or WAKE_LOG)
            _save_woke(item, folder, woke["at"])
    up = gators(items)
    if not up or quiet:
        return None
    stamp = now.isoformat(timespec="seconds")
    if any("entered" not in i["woke"] for i in up):
        for item in up:
            item["woke"].setdefault("entered", stamp)
            item["woke"]["played"] = stamp
            _save_woke(item, folder, item["woke"]["at"])
        return "enter"
    top = up[0]["woke"]
    if (
        top.get("repeats", 0) < REPEATS
        and now - datetime.fromisoformat(top["played"]) >= REPEAT_AFTER
    ):
        top["repeats"] = top.get("repeats", 0) + 1
        top["played"] = stamp
        _save_woke(up[0], folder, top["at"])
        return "return"
    return None


def clear_wake(
    item: dict[str, Any],
    outcome: str,
    now: datetime,
    folder: Path = FOLDER,
    log: Path | None = None,
) -> None:
    """Take the wake off an item, opened or dismissed, and log how it went."""
    _log_wake(item, outcome, now, log or WAKE_LOG)
    at = item.pop("woke")["at"]
    _save_woke(item, folder, at)


def wake_tally(since: datetime | None, log: Path | None = None) -> list[str]:
    """How wakes were handled since `since`, one line per trigger, for the purge (P12)."""
    try:
        lines = (log or WAKE_LOG).read_text().splitlines()
    except OSError:
        return []
    counts: dict[str, dict[str, int]] = {}
    for entry in map(json.loads, lines):
        if since is None or datetime.fromisoformat(entry["at"]) >= since:
            outcomes = counts.setdefault(entry["trigger"], {})
            outcomes[entry["outcome"]] = outcomes.get(entry["outcome"], 0) + 1
    return [
        f"{t}: " + ", ".join(f"{n} {o}" for o, n in counts[t].items())
        for t in TRIGGERS
        if t in counts
    ]


def _save_woke(item: dict[str, Any], folder: Path, at: str) -> None:
    """Write the item's wake back (none removes it) over a fresh read, and only while the file
    still holds the wake that woke at `at`: a park or purge that changed the file meanwhile
    keeps its change, and a newer wake is left alone."""
    path = folder / f"{item['id']}.json"
    try:
        current = json.loads(path.read_text())
    except (OSError, ValueError):
        return  # done or dropped meanwhile
    if (current.get("woke") or {}).get("at") != at:
        return
    if item.get("woke") is None:
        current.pop("woke", None)
    else:
        current["woke"] = item["woke"]
    save(current, folder)


def _log_wake(item: dict[str, Any], outcome: str, now: datetime, log: Path) -> None:
    woke = item["woke"]
    entry = {
        "at": now.isoformat(timespec="seconds"),
        "outcome": outcome,
        "item": item["id"],
        **{k: woke[k] for k in ("trigger", "why", "from", "thread", "mark") if woke.get(k)},
        "woke": woke["at"],
    }
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a") as out:
        out.write(json.dumps(entry) + "\n")


def goal(project: str, path: Path = GOALS_FILE) -> str | None:
    try:
        return json.loads(path.read_text()).get(project)
    except (OSError, ValueError, AttributeError):
        return None


def set_goal(project: str, text: str, path: Path = GOALS_FILE) -> None:
    try:
        goals = json.loads(path.read_text())
    except (OSError, ValueError):
        goals = {}
    goals[project] = text.strip()
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(goals, indent=2))


def board(project: str | None, path: Path | None = None) -> str | None:
    """The Jira project a project's tickets go to, "none" when it has no board (internal work),
    or None when Jimmy has not said."""
    return goal(project, path or BOARDS_FILE) if project else None


def board_key(text: str) -> str | None:
    """The Jira project key in a board or ticket link, or a bare key; "none" stays as it is.
    shortcut: background runs get only the key, so a board on a second Jira site would be looked
    up on the first; give them the saved site too once a project has one."""
    if text.strip().lower() == "none":
        return "none"
    link = re.search(r"(?:/projects/|/browse/|projectKey=)([A-Za-z][A-Za-z0-9_]+)", text)
    bare = re.fullmatch(r"\s*([A-Za-z][A-Za-z0-9_]+)\s*", text)
    found = link or bare
    return found.group(1).upper() if found else None


def set_board(
    project: str, text: str, boards: Path | None = None, sites: Path | None = None
) -> str | None:
    """Save where a project's tickets go, from a link, a key or "none", and answer the key, or
    None when there is none in it. A link also says which site the key is on, so that tickets
    can be linked to."""
    key = board_key(text)
    if key:
        set_goal(project, key, boards or BOARDS_FILE)
        if site := re.match(r"\s*(https://[\w.-]+)/", text):
            set_goal(key, site.group(1), sites or SITES_FILE)
    return key


def age_days(item: dict[str, Any], now: datetime | None = None) -> int:
    created = datetime.fromisoformat(item["created"])
    return ((now or datetime.now(UTC)) - created).days


# What a headless park may use: the two vamp commands it works through, file reads, and the
# read-only Atlassian calls for the sprint (Jira search approved 2026-12-02). Shown to Jimmy
# before first use.
HEADLESS_TOOLS = (
    "Bash(vamp facts *)",
    "Bash(vamp record *)",
    "Read",
    "Grep",
    "Glob",
    "mcp__claude_ai_Atlassian_MCP__getAccessibleAtlassianResources",
    "mcp__claude_ai_Atlassian_MCP__executeRead",
    "mcp__claude_ai_Atlassian_MCP__searchJiraIssuesUsingJql",
)


SKILL = Path.home() / ".claude" / "skills" / "vamp" / "park.md"  # /vamp park follows it


def headless(session_id: str, tags: list[str]) -> list[str]:
    """The command that parks a session without opening it: an unsaved copy of the session
    runs /vamp park with only HEADLESS_TOOLS and nobody to ask. --restricted ignores the settings
    files, so their wider allow rules never reach it; it skips user skills too, so the
    skill's text goes in as the prompt."""
    text = re.sub(r"\A---\n.*?\n---\n", "", SKILL.read_text(), flags=re.S)
    note = (
        f"You are running /vamp park from Jimmy's end-of-day close-out, in a copy of session "
        f"{session_id}. Pass --session {session_id} to every vamp command. Nobody can answer "
        "questions in this run."
    )
    return [
        "claude",
        "-p",
        text.replace("$ARGUMENTS", " ".join(tags) or "none"),
        "--resume",
        session_id,
        "--fork-session",
        "--no-session-persistence",
        "--restricted",
        "--tools",
        "Bash,Read,Grep,Glob",
        "--permission-mode",
        "dontAsk",
        "--allowedTools",
        ",".join(HEADLESS_TOOLS),
        "--append-system-prompt",
        note,
    ]


# Bash that changes something: an in-place edit, a heredoc or tee into a file, a commit or PR,
# SQL that makes or fills a table. shortcut: a pattern, so writes made by a script it runs are
# missed; upgrade if the finder ranks the session that built something below one that read it.
_BASH_WRITES = re.compile(
    r"sed -i|\btee\b|<<|git (commit|push)|gh pr create|"
    r"\b(create|insert|merge|alter)\s+(or\s+replace\s+)?(table|view|into|schema)\b",
    re.I,
)
# A /vamp find (or older /park-find) session holds every term it searched. The JSON-escaped
# newlines match only a real invocation, not a session that wrote this string into code.
FIND_MARKS = (
    rb"<command-message>park-find</command-message>\n<command-name>/park-find</command-name>",
    rb"<command-name>/vamp</command-name>\n<command-args>find",
)


def scan(data: bytes) -> dict[str, Any]:
    """One pass over a transcript for the finder: where and when it last ran, its title and
    goals, the files it wrote, and the text of everything it wrote or changed, lowercased."""
    lines = data.splitlines()
    cwd = last_active = None
    titles: dict[str, str] = {}
    goals: list[str] = []
    wrote: list[str] = []
    written_text: list[str] = []
    for raw in lines:
        if b'"tool_use"' not in raw and b'-title"' not in raw and b"-- handoff --" not in raw:
            continue  # skipping the rest unparsed keeps a scan of every transcript to seconds
        try:
            entry = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if entry.get("type") in ("ai-title", "custom-title"):
            titles[entry["type"]] = entry.get("customTitle") or entry.get("aiTitle")
            continue
        content = (entry.get("message") or {}).get("content")
        if entry.get("type") != "assistant" or entry.get("isSidechain"):
            continue
        cwd = entry.get("cwd") or cwd
        for block in content if isinstance(content, list) else []:
            if block.get("type") == "text":
                found = parse_handoff(block.get("text") or "")
                if found and found.goal and found.goal not in goals:
                    goals.append(found.goal)
            if block.get("type") != "tool_use":
                continue
            name, args = block.get("name") or "", block.get("input") or {}
            if name in WRITE_TOOLS:
                if (file := args.get(WRITE_TOOLS[name])) and file not in wrote:
                    wrote.append(file)
                written_text.append(json.dumps(args, ensure_ascii=False))
            elif name == "Bash" and _BASH_WRITES.search(command := str(args.get("command") or "")):
                written_text.append(command)
            elif name.startswith("mcp__") and _CHANGES.search(_short(name).lower()):
                written_text.append(json.dumps(args, ensure_ascii=False))
    for raw in reversed(lines):
        try:
            entry = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if entry.get("timestamp"):
            last_active, cwd = entry["timestamp"], cwd or entry.get("cwd")
            break
    return {
        "cwd": cwd,
        "last_active": last_active,
        "title": titles.get("custom-title") or titles.get("ai-title"),
        "goals": goals,
        "wrote": wrote,
        "written": "\n".join(written_text).lower(),
    }


def _park_text(item: dict[str, Any]) -> str:
    """What a parked session says about itself, which counts as what it built."""
    fields = ("title", "line", "brief", "wake", "tags", "threads", "artifacts")
    return json.dumps([item.get(k) for k in fields], ensure_ascii=False).lower()


def search(
    terms: list[str],
    threads: tuple[str, ...] = (),
    tabs: dict[str, str] | None = None,
    skip: tuple[str, ...] = (),
    folder: Path = FOLDER,
    claude_dir: Path = CLAUDE_DIR,
) -> list[dict[str, Any]]:
    """Every session that mentions any term, best first: parked sessions, the open tabs in
    `tabs` (session id to tab title) and every transcript on disk. A term the session wrote
    counts three times one it only mentioned, a rare term more than a common one, and a parked
    session waiting on any of `threads` goes to the top."""
    terms = list(dict.fromkeys(t.lower().strip() for t in terms if t.strip()))
    tabs = tabs or {}
    parked = {i["session"]: i for i in load(folder) if i.get("kind") == "session"}
    seen: dict[str, dict[str, Any]] = {}
    for path in (claude_dir / "projects").glob("*/*.jsonl"):
        if path.stem in skip:
            continue
        data = path.read_bytes()
        low = data.lower()
        hits = {t for t in terms if t.encode() in low}
        if any(m in low for m in FIND_MARKS) or not (hits or path.stem in parked):
            continue
        seen[path.stem] = {"mentioned": hits, **scan(data)}
    for session, item in parked.items():  # a parked session outlives its transcript
        if session not in seen and session not in skip:
            seen[session] = {
                "mentioned": set(),
                "cwd": item.get("cwd"),
                "last_active": item.get("last_active"),
                "title": None,
                "goals": [],
                "wrote": (item.get("artifacts") or {}).get("wrote", []),
                "written": "",
            }
    for session, found in seen.items():
        strong = found["written"] + (_park_text(parked[session]) if session in parked else "")
        found["strong"] = {t for t in terms if t in strong}
        found["mentioned"] -= found["strong"]
    having = {t: sum(t in f["strong"] | f["mentioned"] for f in seen.values()) for t in terms}
    weight = {t: math.log(1 + len(seen) / max(1, n)) for t, n in having.items()}
    results = []
    for session, found in seen.items():
        item = parked.get(session)
        wake = bool(item and set(threads) & set(item.get("threads", [])))
        score = sum(3 * weight[t] for t in found["strong"])
        score += sum(weight[t] for t in found["mentioned"]) + (100 if wake else 0)
        if not score:
            continue
        results.append(
            {
                "session": session,
                "score": round(score, 1),
                "title": (item or {}).get("title") or tabs.get(session) or found["title"],
                "cwd": found["cwd"],
                "last_active": found["last_active"],
                "goals": found["goals"][-3:],
                "wrote": found["wrote"][-8:],
                "parked": item and item["id"],
                "parked_line": item and item["line"],
                "wake": item and item.get("wake"),
                "open_tab": tabs.get(session),
                "evidence": {
                    "wake_thread": wake,
                    "wrote": sorted(found["strong"]),
                    "mentioned": sorted(found["mentioned"]),
                },
            }
        )
    return sorted(results, key=lambda r: (r["score"], r["last_active"] or ""), reverse=True)


def written(session_id: str, since: datetime, folder: Path = FOLDER) -> list[dict[str, Any]]:
    """The items parks of `session_id` have written since `since`, session item first."""
    items = [
        i
        for i in load(folder)
        if i.get("session") == session_id and datetime.fromisoformat(i["created"]) >= since
    ]
    return sorted(items, key=lambda i: i["kind"] != "session")
