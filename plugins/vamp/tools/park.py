"""The park list's commands, mounted in `vamp` (`park` itself is an alias until the
2026-12-16 retro). `/vamp park` runs `facts`, `goal` and `record`; `/vamp find` runs `find`
(as `vamp search`) and `open`; `list` shows what is on it."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path

import click

# Allow imports from repo root
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import cmux, park, wakecheck
from lib.handoff import CLAUDE_DIR, clean_title, find_transcript, open_tabs


def _session(session_id: str | None) -> str:
    found = session_id or park.own_session()
    if not found:
        raise click.ClickException("No session: pass --session, or run this inside Claude Code.")
    return found


def _facts(session_id: str) -> dict:
    try:
        return park.facts(session_id)
    except park.ParkError as exc:
        raise click.ClickException(str(exc)) from exc


SESSION = click.option(
    "--session", "session_id", help="Session id; defaults to the session this runs under."
)


@click.group()
def cli() -> None:
    """The park list: sessions and loose ends moved out of open tabs, kept until dealt with."""


@cli.command("facts")
@SESSION
def facts_cmd(session_id: str | None) -> None:
    """Print what the session's transcript shows, as JSON, for the skill to work from."""
    found = _facts(_session(session_id))
    found["project_goal"] = park.goal(found["project"]) if found["project"] else None
    found["board"] = park.board(found["project"]) or "unknown"
    found["titles"] = [
        {k: item.get(k) for k in ("title", "id", "line", "open")}
        for item in park.load()
        if item["kind"] == "session" and item.get("project") == found["project"]
    ]
    found["parked_before"] = [
        {k: item.get(k) for k in ("id", "kind", "line", "tier", "open")}
        for item in park.load()
        if item.get("session") == found["session"]
    ]
    click.echo(json.dumps(found, indent=2))


@cli.command("goal")
@click.argument("project")
@click.argument("text", required=False)
def goal_cmd(project: str, text: str | None) -> None:
    """Show a project's goal, or set it to TEXT."""
    if text:
        park.set_goal(project, text)
        click.echo(f"Goal for {project} saved.")
    else:
        click.echo(park.goal(project) or f"No goal saved for {project}.")


@cli.command("board")
@click.argument("project")
@click.argument("link", required=False)
def board_cmd(project: str, link: str | None) -> None:
    """Show where a project's tickets go, or set it: a Jira board LINK, its key, or none."""
    if link:
        if park.set_board(project, link) is None:
            raise click.ClickException("No Jira project in that; give a board link, a key or none.")
    saved = park.board(project)
    where = {None: "not saved yet", "none": "no board, so no tickets"}.get(saved, saved)
    click.echo(f"Tickets for {project}: {where}")


@cli.command("record")
@SESSION
@click.argument("text", required=False)
def record_cmd(session_id: str | None, text: str | None) -> None:
    """Write a park record, {"session": {...} or null, "tasks": [...]}, from TEXT or stdin.
    A headless park passes TEXT, since its allow rule does not match a heredoc."""
    try:
        payload = json.loads(sys.stdin.read() if text is None else text)
    except json.JSONDecodeError as exc:
        raise click.ClickException(f"The record is not JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise click.ClickException('The record must be an object: {"session": ..., "tasks": [...]}')
    found = _facts(_session(session_id))
    try:
        items = park.record(payload, found, datetime.now().astimezone())
    except park.ParkError as exc:
        raise click.ClickException(str(exc)) from exc
    for item in items:
        click.echo(f"Parked {item['kind']} {item['id']} ({item['tier']}): {item['line']}")


TIER_STYLE = {"soon": {"fg": "yellow", "bold": True}, "someday": {"dim": True}}
RANK = {tier: n for n, tier in enumerate(park.TIERS)}
NAME_COL = max(map(len, park.NAMES)) + 6  # room for a task's indent and a name's number suffix


def _row(item: dict, indent: int, width: int, now: datetime, shown: tuple = ()) -> str:
    """One item on one line: name, tier, line cut to fit, own tags not `shown` above, age."""
    age = park.age_days(item, now)
    tags = [t for t in item.get("tags", []) if t.startswith("#") and t not in shown]
    tail = " ".join(tags + ([f"{age}d"] if age else []))
    room = width - NAME_COL - 8 - len(tail) - 2
    line = item["line"] if len(item["line"]) <= room else item["line"][: room - 1] + "…"
    name = click.style(f"{' ' * indent}{item['id']:<{NAME_COL - indent}}", fg="cyan")
    tier = click.style(f"{item['tier']:<8}", **TIER_STYLE.get(item["tier"], {}))
    text = click.style(line, bold=item["kind"] == "session")
    return f"{name}{tier}{text}" + (f"{' ' * (room - len(line))}  {tail}" if tail else "")


def _head(group: list[dict]) -> dict | None:
    return next((i for i in group if i["kind"] == "session"), None)


@cli.command("list")
def list_cmd() -> None:
    """Show the list grouped by the session each item came from, most urgent group first."""
    items = park.load()
    if not items:
        click.echo("The park list is empty.")
        return
    width = min(shutil.get_terminal_size((120, 24)).columns, 140)
    now = datetime.now(UTC)
    sessions: dict[str, list[dict]] = {}
    for item in items:
        sessions.setdefault(item["session"], []).append(item)
    # Related sessions share a title, so a title heads every session parked under it.
    topics: dict[str, list[list[dict]]] = {}
    for group in sessions.values():
        head = _head(group)
        where = group[0].get("project") or "?"
        title = (head or group[0]).get("title") or f"Tasks from a {where} session"
        topics.setdefault(title, []).append(group)

    def rank(group: list[dict]) -> int:
        return min(RANK[i["tier"]] for i in group)

    for title, groups in sorted(topics.items(), key=lambda t: min(map(rank, t[1]))):
        click.echo(click.style(title, bold=True, underline=True))
        for group in sorted(groups, key=rank):
            head = _head(group)
            if head:
                click.echo(_row(head, 2, width, now))
            shown = tuple(head["tags"]) if head else ()
            tasks = sorted((i for i in group if i["kind"] == "task"), key=lambda i: RANK[i["tier"]])
            for task in tasks:
                click.echo(_row(task, 4 if head else 2, width, now, shown))
        click.echo()
    count = {tier: sum(i["tier"] == tier for i in items) for tier in park.TIERS}
    sessions = sum(i["kind"] == "session" for i in items)
    click.echo(
        f"{sessions} sessions, {len(items) - sessions} tasks: "
        + ", ".join(f"{n} {tier}" for tier, n in count.items())
        + ".\nBold rows are parked sessions; the rows under each are the tasks moved out of it."
        + "\n`vamp show <name>` prints one in full; `vamp resume <name>` reopens it."
    )


def _item(name: str) -> dict:
    item = park.find(name)
    if item is None:
        raise click.ClickException(f"Nothing called {name} on the list; `vamp list` has names.")
    return item


NAME = click.argument("name")


@cli.command("show")
@NAME
def show_cmd(name: str) -> None:
    """Print one item in full."""
    item = _item(name)
    click.echo(f"{click.style(item['id'], bold=True)}  {item['line']}")
    fields = [
        ("Title", item.get("title")),
        ("Tier", item["tier"] + (f", {item['fact']}" if item.get("fact") else "")),
        ("Due", item.get("due")),
        ("Detail", item.get("detail")),
        ("Asked", item.get("asked")),
        ("Wake", item.get("wake")),
        ("Threads", " ".join(item.get("threads") or [])),
        ("Tags", " ".join(item.get("tags") or [])),
        ("Parked", item["created"]),
        ("Resume", f"vamp resume {item['id']}"),
    ]
    for label, value in fields:
        if value:
            click.echo(f"{label + ':':<9}{value}")
    for loose_end in item.get("open") or []:
        click.echo(f"{'Open:':<9}{loose_end}")
    if item.get("brief"):
        click.echo("\n" + item["brief"])


def launch(
    item: dict, fork: bool, fresh: bool, claude_dir: Path = CLAUDE_DIR
) -> tuple[Path, list[str], str | None]:
    """Where to start Claude, the command, and why it starts fresh when it could not resume.
    A session resumes in its own folder; a task, or a session that cannot resume, starts a new
    session from what was parked."""
    cwd, why, brief = Path(item["cwd"]), None, item.get("brief")
    if item["kind"] == "session" and not (fresh and brief):
        if not cwd.is_dir():
            why = f"{cwd} is gone"
        elif find_transcript(item["session"], claude_dir) is None:
            why = "the session's history has expired"
        elif fresh:  # never parked, so no brief: compact a copy instead
            return cwd, ["claude", "--resume", item["session"], "--fork-session", "/compact"], None
        else:
            fork_flag = ["--fork-session"] if fork else []
            return cwd, ["claude", "--resume", item["session"], *fork_flag], None
        if not brief:
            raise click.ClickException(f"Cannot open it: {why}, and it was never parked.")
    while not cwd.is_dir():
        cwd = cwd.parent
    if item["kind"] == "session":
        prompt = f"Pick up this parked work. First check where things stand now.\n\n{item['brief']}"
    else:
        parts = [
            f"A task parked from an earlier session: {item['line']}",
            item.get("detail"),
            item.get("fact") and f"Why it matters: {item['fact']}",
            item.get("due") and f"Due: {item['due']}",
            f"It came from session {item['session']}, cwd {item['cwd']}.",
        ]
        prompt = "\n".join(part for part in parts if part)
    return cwd, ["claude", prompt], why


@cli.command("resume")
@NAME
@click.option("--fork", is_flag=True, help="Branch off a copy; the parked session stays as it was.")
@click.option("--fresh", is_flag=True, help="Start a new session from the restart brief.")
def resume_cmd(name: str, fork: bool, fresh: bool) -> None:
    """Open a parked session again in its folder. A task starts a new session to do it."""
    item = _item(name)
    cwd, argv, why = launch(item, fork, fresh)
    if why:
        click.echo(f"Starting fresh from the brief: {why}.")
    click.echo(f"When it is finished: vamp done {item['id']}")
    os.chdir(cwd)
    os.execvp(argv[0], argv)


@cli.command("find")
@click.argument("terms", nargs=-1, required=True)
@click.option(
    "--thread",
    "threads",
    multiple=True,
    help="A thread asked about, as parked: gmail:<id>, slack:<link>. Repeat for a forked thread.",
)
@click.option("--limit", default=5, show_default=True, help="How many sessions to print.")
def find_cmd(terms: tuple[str, ...], threads: tuple[str, ...], limit: int) -> None:
    """Print, as JSON for /vamp find, the sessions that wrote or mentioned TERMS, best
    first: parked ones, open tabs and every transcript on disk."""
    tabs = {sid: clean_title(tab.title) for sid, tab in open_tabs().items()}
    found = park.search(list(terms), threads, tabs, skip=(park.own_session() or "",))
    click.echo(json.dumps({"matched": len(found), "sessions": found[:limit]}, indent=2))


def _by_session(session_id: str) -> dict:
    """A session by its id, in the shape `launch` takes: its park item if parked."""
    if parked := [i for i in park.load() if i["kind"] == "session" and i["session"] == session_id]:
        return parked[0]
    path = find_transcript(session_id)
    found = park.scan(path.read_bytes()) if path else {}
    if not found.get("cwd"):
        raise click.ClickException(f"Nothing called {session_id} on the list or on disk.")
    return {"kind": "session", "session": session_id, "cwd": found["cwd"], "title": found["title"]}


@cli.command("open")
@click.argument("target", required=False)
@click.option("--fork", is_flag=True, help="Branch off a copy; the original stays as it was.")
@click.option(
    "--fresh", is_flag=True, help="Compact and restart: from the restart brief when parked."
)
@click.option(
    "--cwd",
    "new_cwd",
    type=click.Path(exists=True, file_okay=False),
    help="With no TARGET: start a new session here from the brief on stdin.",
)
def open_cmd(target: str | None, fork: bool, fresh: bool, new_cwd: str | None) -> None:
    """Open what the finder picked in a new cmux workspace and switch to it. TARGET is a park
    name or a session id; continuing a session already open in a tab switches to that tab."""
    if target is None:
        brief = "" if new_cwd is None else sys.stdin.read().strip()
        if not brief:
            raise click.ClickException("Give a park name or session id, or --cwd and a brief.")
        cwd, argv, title = Path(new_cwd), ["claude", brief], None
    else:
        click.echo(open_item(park.find(target) or _by_session(target), fork, fresh))
        return
    try:
        cmux.new_workspace(str(cwd), shlex.join(argv), title)
    except cmux.CmuxError as exc:
        raise click.ClickException(f"cmux would not open it: {exc}") from exc
    click.echo(f"Opened in a new workspace in {cwd}: {shlex.join(argv)[:80]}")


def open_item(item: dict, fork: bool = False, fresh: bool = False, behind: bool = False) -> str:
    """Open an item in a new cmux workspace and switch to it, or switch to its tab when the
    session is open and being continued; say which. With `behind`, for the purge, cmux stays
    where it is. Shared by `vamp open`, the alligator's Start, the queue and the page."""
    tab = open_tabs().get(item["session"])
    if item["kind"] == "session" and tab and not (fork or fresh):
        if behind:
            return f"Already open in its tab, {clean_title(tab.title)}."
        cmux.jump(tab.workspace_ref, tab.surface_ref)
        return f"Switched to its open tab, {clean_title(tab.title)}."
    cwd, argv, why = launch(item, fork, fresh)
    try:
        cmux.new_workspace(str(cwd), shlex.join(argv), item.get("title"), focus=not behind)
    except cmux.CmuxError as exc:
        raise click.ClickException(f"cmux would not open it: {exc}") from exc
    fresh_note = f"Starting fresh from the brief: {why}.\n" if why else ""
    return f"{fresh_note}Opened in a new workspace in {cwd}: {shlex.join(argv)[:80]}"


@cli.command("wake")
@NAME
@click.option("--trigger", type=click.Choice(park.TRIGGERS), required=True, help="What it is.")
@click.option("--why", required=True, help="One line: what came in and what it needs.")
@click.option("--from", "sender", help="Who it came from.")
@click.option("--thread", help="The thread that moved, as parked: gmail:<id>, slack:<link>.")
def wake_cmd(name: str, trigger: str, why: str, sender: str | None, thread: str | None) -> None:
    """Mark that an item's thread moved, for the queue and, unless it is an FYI, the alligator
    on the Bar. The wake checks run this; only Jimmy clears it."""
    item = _item(name)
    if park.wake(item, trigger, why, datetime.now().astimezone(), sender, thread):
        click.echo(f"Woke {item['id']} ({trigger}): {why}")
    else:
        click.echo(f"{item['id']} already has this wake, or an alligator an FYI cannot replace.")


@cli.command("check")
@click.option("--model", type=click.Choice(sorted(wakecheck.BUDGET_USD)), help="Run now with it.")
@click.option("--dry-run", is_flag=True, help="Print what it would change and save nothing.")
def check_cmd(model: str | None, dry_run: bool) -> None:
    """Read the threads parked items wait on and wake the ones that moved (decision P9).
    launchd runs it every 15 minutes; it does nothing outside weekdays 7:00-19:00 unless
    --model is given."""
    now = datetime.now().astimezone()
    model = model or wakecheck.due_model(now, wakecheck.last_opus())
    items = park.load()
    if model is None or not wakecheck.watched(items):
        return
    text = wakecheck.prompt(items, model == "opus", wakecheck.recent_outcomes())
    entry: dict = {"at": now.isoformat(timespec="seconds"), "model": model}
    try:
        out = wakecheck.run(text, model)
    except wakecheck.CheckError as exc:
        if not dry_run:
            wakecheck.record(entry | {"error": str(exc)})
        raise click.ClickException(str(exc)) from exc
    answer = out["structured_output"]
    # Decided over a fresh read: the run takes minutes, and he may have cleared a wake meanwhile.
    changes = wakecheck.decide(park.load(), answer, model == "opus")
    said = (
        [f"would change {c['id']}: {json.dumps(c)}" for c in changes]
        if dry_run
        else (wakecheck.apply(changes, now))
    )
    unreadable = answer.get("unreadable") or []
    entry |= {
        "items": len(wakecheck.watched(items)),
        "changed": said,
        "unreadable": unreadable,
        "cost_usd": out.get("total_cost_usd"),
    }
    if not dry_run:
        wakecheck.record(entry)
    for line in said + [f"Could not read {ref}" for ref in unreadable]:
        click.echo(line)
    click.echo(f"{model} check of {entry['items']} items, ${entry['cost_usd'] or 0:.3f}.")


@cli.command("archived")
def archived_cmd() -> None:
    """Show what the purge archived, which stays off the list until unarchived."""
    items = park.load(park.FOLDER / park.ARCHIVE)
    if not items:
        click.echo("Nothing is archived.")
        return
    width = min(shutil.get_terminal_size((120, 24)).columns, 140)
    now, title = datetime.now(UTC), object()
    for item in sorted(items, key=lambda i: (i.get("title") or "", i["kind"] != "session")):
        if item.get("title") != title:
            title = item.get("title")
            click.echo(click.style(title or "Loose tasks", bold=True, underline=True))
        click.echo(_row(item, 2, width, now))
    click.echo("`vamp unarchive <name>` puts one back on the list.")


@cli.command("unarchive")
@NAME
def unarchive_cmd(name: str) -> None:
    """Put an archived item back on the list."""
    item = park.find(name, park.FOLDER / park.ARCHIVE)
    if item is None:
        raise click.ClickException(f"Nothing called {name} archived; `vamp archived` has names.")
    back = park.unarchive(item, park.FOLDER)
    click.echo(f"Back on the list as {back['id']}: {back['line']}")


@cli.command("done")
@NAME
def done_cmd(name: str) -> None:
    """Take an item off the list once it is dealt with."""
    item = _item(name)
    park.done(item, datetime.now().astimezone())
    click.echo(f"Done: {item['id']}, {item['line']}")


if __name__ == "__main__":
    cli()
