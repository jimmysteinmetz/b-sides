"""Queue of Claude Code sessions in cmux that are waiting on you, with a jump key."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import textwrap
import time
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path

import click

# Allow imports from repo root
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import closeout, countdown, park, purgerun
from lib.busybar.characters import display_name
from lib.cmux import CmuxError, close_tab, jump, new_workspace
from lib.handoff import (
    Card,
    clean_title,
    format_age,
    live_sessions,
    load_open,
    load_queue,
    open_tabs,
)
from tools.bar import load_cast, start_countdown
from tools.park import _row as park_row
from tools.park import launch, open_item

STATE_LABEL = {"asked": "asked you", "done": "done", "working": "working"}
FOOTER = "[1-9] jump   [s] sweep   [f] focus   [r] refresh   [q] quit"


def _span(minutes: int) -> str:
    return f"{minutes}m" if minutes < 100 else f"{minutes // 60}h"


def due_label(due: date, today: date) -> str:
    days = (due - today).days
    if days < 0:
        return "overdue"
    if days < 2:
        return "due today" if days == 0 else "due tomorrow"
    return f"due {due:%a}" if days < 7 else f"due {due:%b} {due.day}"


def fits(cards: list[Card], runway: int) -> list[int]:
    """Numbers of the cards that fit before the next call or busy block, taken in queue order."""
    picked, left = [], runway
    for n, card in enumerate(cards, 1):
        if card.minutes is not None and card.minutes <= left:
            picked.append(n)
            left -= card.minutes
    return picked


def card_lines(n: int, card: Card, name: str | None, now: datetime, width: int) -> list[str]:
    """One card: its numbered row, then Goal, Check, Needs or Last. `name` is the character
    column, None to leave the column out."""
    title = card.title if len(card.title) <= 19 else card.title[:18] + "…"
    age = format_age(card.since, now)
    takes = f"takes {_span(card.minutes)}" if card.minutes is not None else ""
    who = f"{name:<11}" if name is not None else ""
    row = f"{n:<3}{who}{title:<20}{STATE_LABEL[card.state]:<13}{age:>3}   {takes:<9}   "
    tags = (card.client, due_label(card.due, now.astimezone().date()) if card.due else None)
    lines = [(row + ", ".join(tag for tag in tags if tag)).rstrip()]
    fields = (
        ("Goal", card.goal),
        ("Check", card.check),
        ("Needs", card.needs),
        ("Last", card.last_line),
    )
    return lines + _fields(fields, width, 7)


def _fields(fields: tuple[tuple[str, str | None], ...], width: int, pad: int) -> list[str]:
    """Labelled lines under a card, each wrapped to three lines at most; empty ones left out."""
    lines = []
    for label, value in fields:
        if value:
            lines += textwrap.wrap(
                value,
                width=max(width, 40),
                initial_indent=f"   {label + ':':<{pad}}",
                subsequent_indent=" " * (3 + pad),
                max_lines=3,
                placeholder=" …",
            )
    return lines


def wake_lines(n: int, item: dict, now: datetime, width: int) -> list[str]:
    """A parked item that woke: the alligator while it is up, else a plain wake card."""
    woke = item["woke"]
    kind = "ALLIGATOR" if park.gator_up(item) else "WAKE"
    age = format_age(datetime.fromisoformat(woke["at"]), now)
    row = (
        f"{n:<3}{kind:<11}{item['id']:<20}{woke['trigger']:<13}{age:>3}   {item.get('title') or ''}"
    )
    fields = (("Why", woke["why"]), ("From", woke.get("from")), ("Item", item["line"]))
    return [row.rstrip()] + _fields(fields, width, 7)


def render(
    cards: list[Card],
    now: datetime,
    width: int = 80,
    footer: bool = False,
    runway: int | None = None,
    cast: dict[str, str] | None = None,
    timer: countdown.Countdown | None = None,
    wakes: list[dict] | None = None,
) -> str:
    """The queue as text. `cast` names the character standing in for each session on the Bar,
    as the daemon assigned it; sessions it has not cast yet get a blank. Parked items that
    woke (`wakes`, from `park.woken`) come first and take the first numbers.
    """
    wakes = wakes or []
    head = f"QUEUE   {len(cards)} waiting"
    if runway is not None:
        head += f"   {_span(runway)} free"
        if any(card.minutes is not None for card in cards):
            numbers = [str(n + len(wakes)) for n in fits(cards, runway)]
            head += "   fits: " + (", ".join(numbers) or "none")
    if timer and not timer.over(now):
        head += f"   {timer.kind.lower()} {_span(timer.left_min(now))} left"
    lines = [head, ""]
    for n, item in enumerate(wakes, 1):
        lines += wake_lines(n, item, now, width)
        lines.append("")
    cast = cast or {}
    names = [display_name(cast[c.session_id]) if c.session_id in cast else "" for c in cards]
    for n, (card, name) in enumerate(zip(cards, names), len(wakes) + 1):
        lines += card_lines(n, card, name if any(names) else None, now, width)
        lines.append("")
    if footer:
        lines.append(FOOTER.replace("[r]", "[x] dismiss 1   [r]") if wakes else FOOTER)
    return "\n".join(lines).rstrip()


def _load() -> list[Card]:
    try:
        return load_queue()
    except CmuxError as exc:
        raise click.ClickException(f"cmux unavailable: {exc}") from exc


def _wakes() -> list[dict]:
    return park.woken(park.load())


def _runway() -> int | None:
    """Minutes until the next call or busy block, or None when there is none or no calendar."""
    try:
        from lib import gcal

        now = datetime.now().astimezone()
        return gcal.summarize(gcal.fetch_events(now), now).runway_min
    except Exception:  # the queue has to open with or without calendar access
        return None


PARK_WAIT_S = 900  # a park still running by then keeps going; the close-out moves on
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

Parking = tuple[subprocess.Popen[bytes] | None, Path, datetime]  # process, log, started


def _start_park(card: Card, tags: list[str]) -> Parking:
    """Park a session headlessly in its own folder, in the background. It is its own process
    group, so neither Ctrl-C nor the close-out ending stops it; its output goes to a log."""
    since = datetime.now().astimezone().replace(microsecond=0)
    log = park.FOLDER / "runs" / f"{card.session_id}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "CMUX_CLAUDE_HOOKS_DISABLED": "1"}  # cmux leaves the copy alone
    with log.open("w") as out:
        try:
            proc = subprocess.Popen(
                park.headless(card.session_id, tags),
                cwd=card.cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        except OSError as exc:  # claude missing, or the session's folder gone
            out.write(f"Could not start: {exc}\n")
            proc = None
    return proc, log, since


def _wait_parks(parks: dict[str, Parking], timeout: float = PARK_WAIT_S) -> None:
    """Wait for the background parks, counting them off. Ctrl-C or the timeout ends the wait,
    not the parks."""
    procs = [proc for proc, _, _ in parks.values() if proc]
    deadline = time.monotonic() + timeout
    try:
        while True:
            running = sum(p.poll() is None for p in procs)
            click.echo(f"\rParking: {len(procs) - running} of {len(procs)} runs ended", nl=False)
            if not running or time.monotonic() >= deadline:
                break
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    click.echo("")


def _park_results(parks: dict[str, Parking], entries: list[dict]) -> None:
    """Print what each park wrote, and name the park in its close-out entry. A session the
    skill found already parked, with nothing new to add, counts as parked. A park that did
    not finish leaves its session carried over, with a next step saying so."""
    for e in entries:
        if e["session"] not in parks:
            continue
        proc, log, since = parks[e["session"]]
        running = proc is not None and proc.poll() is None
        items = [] if running else park.written(e["session"], since, park.FOLDER)
        found = items or ([] if running else park.written(e["session"], EPOCH, park.FOLDER))
        if found and found[0]["kind"] == "session":
            head, tasks = found[0], len(items) - 1
            e["parked"] = head["id"]
            more = f" (+{tasks} task{'s' * (tasks != 1)})" if tasks > 0 else ""
            said = "Parked" if items else "Already parked"
            click.echo(f"{said} {head['id']} ({head['tier']}): {head['line']}{more}")
            continue
        e["next"] = "Park it: the close-out park did not finish"
        # The skill's report leads with its outcome; its last line is only a sign-off.
        lines = [] if running else [ln for ln in log.read_text().splitlines() if ln.strip()]
        first = textwrap.shorten(lines[0], 160, placeholder=" …") if lines else "no output"
        click.echo(f"Not parked: {e['title']}: {'still running' if running else first}")
        click.echo(f"   Log: {log}")


def _close_tabs(cards: list[Card], entries: list[dict]) -> None:
    """Offer once to close the tabs of sessions parked or finished. Never a session without a
    cmux tab, nor one that is working or waiting on a question right now."""
    live = live_sessions()
    stirring = {sid for sid, s in live.items() if s.get("status") in ("busy", "waiting")}
    tabs = [
        (card, e)
        for card, e in zip(cards, entries, strict=True)
        if (e["parked"] or e["finished"]) and card.surface_ref and card.session_id not in stirring
    ]
    if not tabs:
        return
    parked = sum(bool(e["parked"]) for _, e in tabs)
    if not click.confirm(f"Close {parked} parked and {len(tabs) - parked} finished tabs?", True):
        return
    for card, _ in tabs:
        try:
            close_tab(card.workspace_ref, card.surface_ref)
        except CmuxError as exc:
            click.echo(f"Could not close {card.title}: {exc}", err=True)


def close_out() -> None:
    """Ask for a next step, finished or park for every open session; park in the background;
    save, upload, offer to close the tabs dealt with, darken the Bar."""
    cards, cast = load_open(), load_cast()
    before_at, before = closeout.previous()
    width = shutil.get_terminal_size().columns
    click.echo(
        f"CLOSE-OUT   {len(cards)} open sessions.   Enter keeps [..], d = finished, "
        "p = park (p #tag adds tags)."
    )
    entries, parks = [], {}
    for n, card in enumerate(cards, 1):
        click.echo("")
        name = display_name(cast[card.session_id]) if card.session_id in cast else None
        now = datetime.now(UTC)
        click.echo("\n".join(card_lines(n, card, name, now, width)))
        hint = closeout.suggest(card, before.get(card.session_id), before_at)
        shown = "Needs" if hint and hint == card.needs else hint  # the card already shows it
        answer = click.prompt(
            f"   Next [{shown}]" if shown else "   Next", default=hint, show_default=False
        )
        entries.append(closeout.entry(card, answer))
        tags = closeout.park_tags(answer)
        if tags is not None:
            parks[card.session_id] = _start_park(card, tags)
    if parks:
        click.echo("")
        _wait_parks(parks)
        _park_results(parks, entries)
    now = datetime.now().astimezone()
    countdown.finish(now, cancelled=True)  # the day is over; Do Not Disturb goes off with it
    path = closeout.save(entries, now)
    finished = sum(e["finished"] for e in entries)
    parked = sum(bool(e["parked"]) for e in entries)
    carried = len(entries) - finished - parked
    click.echo(f"\nSaved {path}: {carried} carried over, {parked} parked, {finished} finished.")
    try:
        click.echo(f"Uploaded to {closeout.upload(path)}.")
    except Exception as exc:  # the local file is what counts; the morning brief goes without
        click.echo(f"Upload failed, kept locally: {type(exc).__name__}: {exc}", err=True)
    _close_tabs(cards, entries)
    click.echo("The Bar goes dark until tomorrow.")


def morning(now: datetime, width: int = 80) -> str:
    """The review to start the day with: each session the last close-out carried over, with
    the next step written for it, then the park list's soon items, dated ones first."""
    closed_at, entries = closeout.previous()
    if closed_at is None:
        return "No close-out saved yet."
    items = park.load()
    parked = {i["session"]: i for i in items if i["kind"] == "session"}
    carried = [e for e in entries.values() if not e["finished"] and not e["parked"]]
    lines = [f"MORNING   {len(carried)} carried over from {closed_at:%a %b} {closed_at.day}", ""]
    for n, e in enumerate(carried, 1):
        lines.append(f"{n:<3}{e['title']}" + (f"   {e['client']}" if e["client"] else ""))
        later = parked.get(e["session"])  # parked by hand since, or before
        for label, value in (
            ("Next", e["next"] or "none written"),
            ("Parked", later and f"{later['id']} ({later['tier']}): {later['line']}"),
        ):
            if value:
                lines += textwrap.wrap(
                    value,
                    width=max(width, 40),
                    initial_indent=f"   {label + ':':<8}",
                    subsequent_indent=" " * 11,
                    max_lines=3,
                    placeholder=" …",
                )
        lines.append("")
    soon = sorted(
        (i for i in items if i["tier"] == "soon"), key=lambda i: (i.get("due") or "~", i["created"])
    )
    if woken := park.woken(items):
        lines.append(f"WOKE   {len(woken)}")
        for n, item in enumerate(woken, 1):
            lines += wake_lines(n, item, now, max(width, 60))
        lines.append("")
    lines.append(f"SOON ON THE PARK LIST   {len(soon)}")
    lines += [park_row(i, 2, max(width, 60), now) for i in soon]
    return "\n".join(lines).rstrip()


EXPIRY_WARN_DAYS = 7  # the next purge is a week away
PAD = 12  # room for the longest label on a purge card, "Waiting on:"


def purge_keys(
    item: dict, flipped: bool, board: str | None, do: str | None
) -> dict[str, tuple[str, str | None]]:
    """The keys a card takes: key -> (action, label, or None when not shown). An item kept
    through park.FLIP_AFTER purges untouched is dropped by Enter; k and x work on every card.
    Archive puts one away for later, off the list. A task also takes g when the scan found
    something a background run can `do`, and t when its project has a Jira `board`."""
    keys = {
        "\r": ("dropped", "Enter drop (not doing it)") if flipped else ("kept", "Enter keep"),
        "k": ("kept", "k keep" if flipped else None),
        "d": ("done", "d done (handled)"),
        "x": ("dropped", None if flipped else "x drop (not doing it)"),
        "a": ("archived", "a archive (maybe later)"),
        "r": ("resumed", "r resume"),
    }
    if item["kind"] == "task":
        if do:
            keys["g"] = ("started", f"g do it in the background: {do}")
        if board and board != "none":
            keys["t"] = ("ticketed", f"t ticket in {board}")
    keys["q"] = ("stop", "q stop")
    return keys


def group_lines(topic: str | None, count: int, head: dict | None, width: int) -> list[str]:
    """The header over a topic's items: what its session set out to do, what it was waiting
    on and when it was last worked, so the tasks under it read in context."""
    rule = f"━━ {topic or 'No topic'}  ({count} item{'s' * (count != 1)})"
    lines = [click.style(rule, bold=True)]
    if head is None:
        return lines
    worked = []
    if head.get("last_active"):
        at = datetime.fromisoformat(head["last_active"]).astimezone()
        worked.append(f"{at:%a %b} {at.day}")
    worked.append(head.get("project"))
    if head.get("outcome"):
        worked.append(f"session closed as {head['outcome']} {head['closed'][5:10]}")
    fields = (
        ("Goal", purgerun.goal(head)),
        ("Waiting on", head.get("wake")),
        ("Worked", ", ".join(w for w in worked if w)),
    )
    return lines + _fields(fields, width, PAD)


def purge_lines(
    n: int,
    total: int,
    item: dict,
    now: datetime,
    width: int,
    like: dict | None,
    news: dict | None = None,
    shown_wake: str | None = None,
) -> list[str]:
    """One item in the purge: its numbered row and line, then what helps decide on it: the
    scan's news first. What the topic header already says (`shown_wake`) is not repeated."""
    lines = [f"{n}/{total}  {item['id']:<12}{item['tier']:<9}{item['kind']}"]
    lines.append(f"   {item['line']}")
    context = None
    if item["kind"] == "session":
        days = park.expires_in(item["session"], now)
        if days is None:
            context = "transcript gone; resuming starts fresh from the brief"
        elif days <= EXPIRY_WARN_DAYS:
            context = f"expires in {days} day{'s' * (days != 1)}; resume before then to keep it"
    kept = item.get("purges", 0)
    age = park.age_days(item, now)
    parked = f"parked {age} day{'s' * (age != 1)} ago" if age else "parked today"
    if kept:
        parked += f", kept through {kept} purge{'s' * (kept != 1)} untouched"
    due = item.get("due") and due_label(date.fromisoformat(item["due"]), now.date())
    finished = news and news.get("status") == "finished"
    fields = (
        ("Now", news and ("Looks finished: " if finished else "") + str(news.get("now") or "")),
        ("Why", item.get("fact")),
        ("Due", due),
        ("Detail", item.get("detail")),
        ("Waiting on", item.get("wake") if item.get("wake") != shown_wake else None),
        ("Context", context),
        ("Same as", like and f"{like['id']}, {like['line']} (drop one)"),
        ("Age", parked[0].upper() + parked[1:]),
    )
    # Every loose end shows in full: dropping the session drops them with it.
    loose = item.get("open") or []
    return (
        lines
        + _fields(fields, width, PAD)
        + [f"   {'' if n else 'Open:':<{PAD}}{text}" for n, text in enumerate(loose)]
    )


def _purge_key(keys: dict[str, tuple[str, str | None]]) -> str:
    """The action for the next key pressed that this card takes."""
    while True:
        try:
            key = click.getchar().lower()
        except (KeyboardInterrupt, EOFError):
            return "stop"
        key = "\r" if key == "\n" else key
        if key in keys:
            return keys[key][0]


def _resume_behind(item: dict, tabs: dict) -> bool:
    """Open a parked item in a new cmux workspace without leaving the purge. A session already
    open in a tab stays there. False when it could not be opened."""
    if item["kind"] == "session" and item["session"] in tabs:
        click.echo(f"   Already open in {clean_title(tabs[item['session']].title)}.")
        return True
    try:
        cwd, argv, why = launch(item, fork=False, fresh=False)
        new_workspace(str(cwd), shlex.join(argv), item.get("title"), focus=False)
    except (click.ClickException, CmuxError) as exc:
        click.echo(f"   Could not open it: {exc}")
        return False
    click.echo("   Opened in a new workspace" + (f", fresh from the brief: {why}." if why else "."))
    return True


def _run_context(topic: str | None, head: dict | None, news: dict | None) -> str:
    """What a background run is told about where its task came from."""
    head = head or {}
    parts = [
        topic and f"Topic: {topic}",
        purgerun.goal(head) and f"The session it came from set out to: {purgerun.goal(head)}",
        head.get("wake") and f"That session was waiting on: {head['wake']}",
        news and news.get("now") and f"News found today: {news['now']}",
    ]
    return "\n".join(p for p in parts if p)


def purge() -> None:
    """Walk the park list by topic, one key per item: keep, done, drop, archive, resume, or for
    a task, do it or ticket it in the background. A scan for news on every item comes first."""
    if not sys.stdin.isatty():
        raise click.ClickException("The purge reads single keys: run it in a terminal.")
    items = sorted(
        park.load(), key=lambda i: (i.get("title") or "", i["kind"] != "session", i["created"])
    )
    left, tabs, tally, runs = list(items), open_tabs(), Counter(), []
    width = shutil.get_terminal_size().columns
    click.echo(f"PURGE   {len(items)} parked items, grouped by topic.")
    if tally_lines := park.wake_tally(park.last_purge()):
        click.echo("Wakes since the last purge: " + "; ".join(tally_lines) + ".")
    news: dict[str, dict] = {}
    if items:
        click.echo("Checking Jira, Slack and Gmail for news on each item: a few minutes, ^C skips.")
        try:
            news, said = purgerun.scan(items, datetime.now().astimezone())
        except KeyboardInterrupt:
            said = "Scan skipped."
        click.echo(said)
    topic: object = object()  # no topic yet; a title can be None
    for n, item in enumerate(items, 1):
        now = datetime.now().astimezone()
        click.echo("\n" + "#" * width)  # above the topic header too, so it reads with its items
        if item.get("title") != topic:
            topic = item.get("title")
            group = [i for i in items if i.get("title") == topic]
            # Sessions sort first, so this is the topic's session, or the one its tasks came from.
            head = park.parked_session(group[0]["session"], items)
            click.echo("\n".join(group_lines(item.get("title"), len(group), head, width)))
        found = news.get(item["id"]) or {}
        same = found.get("same_as")
        like = next((i for i in left if i["id"] == same and i is not item), None)
        lines = purge_lines(n, len(items), item, now, width, like, found, head and head.get("wake"))
        click.echo("\n" + "\n".join(lines))
        board = park.board(item.get("project"))
        keys = purge_keys(item, item.get("purges", 0) >= park.FLIP_AFTER, board, found.get("do"))
        click.echo("   " + "   ".join(label for _, label in keys.values() if label))
        action = _purge_key(keys)
        if action == "stop":
            break
        # A park running meanwhile may have replaced this item; never write over it. Write over
        # a fresh read, so a wake that came in while the card was up stays.
        fresh = park.find(item["id"]) or {}
        if fresh.get("created") != item["created"]:
            click.echo("   Changed since the purge began; left as it is.")
            continue
        if action in ("started", "ticketed"):
            context = _run_context(item.get("title"), head, found)
            ticket_in = board if action == "ticketed" else None
            if action == "started":  # he picked what the card offered, so it does no more
                context += f"\nDo exactly this and no more: {found['do']}"
            runs.append((item, action, *purgerun.start(item, context, ticket_in)))
            click.echo("   Started in the background; the result comes at the end.")
            tally["started in the background"] += 1
            continue
        if action in ("done", "dropped"):
            park.done(fresh, now, outcome=action)
            left.remove(item)
        elif action == "archived":
            park.archive(fresh, now)
            left.remove(item)
        else:
            if action == "resumed" and not _resume_behind(item, tabs):
                continue
            # Keeping counts one more purge survived untouched; resuming touches it.
            fresh["purges"] = item.get("purges", 0) + 1 if action == "kept" else 0
            park.save(fresh)
        click.echo(f"   {action.capitalize()}.")
        tally[action] += 1
    park.mark_purged(datetime.now().astimezone())
    summary = ", ".join(f"{count} {action}" for action, count in tally.items()) or "nothing changed"
    click.echo(f"\nPurged {sum(tally.values())} of {len(items)}: {summary}.")
    if tally["archived"]:
        click.echo(
            "`vamp archived` lists what is archived; `vamp unarchive <name>` brings one back."
        )
    if runs:
        click.echo(f"Waiting on {len(runs)} background run{'s' * (len(runs) != 1)}…")
    for item, action, proc, log in runs:
        now = datetime.now().astimezone()
        got = purgerun.finish(proc, log, now)
        fresh = park.find(item["id"]) or {}
        if got["done"] and fresh.get("created") == item["created"]:
            park.done(fresh, now, outcome="done" if action == "started" else action)
        said = got["said"] or "no answer"
        click.echo(f"  {item['id']}: " + (said if got["done"] else f"not done, kept: {said}"))
        for link in got["created"]:
            click.echo(f"      {link}")


@click.command()
@click.option("--once", is_flag=True, help="Print the queue and exit without reading keys.")
@click.option("--eod", is_flag=True, help="Close out the day: a next step for every session.")
@click.option("--morning", "show_morning", is_flag=True, help="Review the last close-out.")
@click.option("--brief", "show_brief", is_flag=True, help="Write up the day for reading.")
@click.option("--purge", "purging", is_flag=True, help="Walk the park list: keep, done or drop.")
def cli(once: bool, eod: bool, show_morning: bool, show_brief: bool, purging: bool) -> None:
    """List Claude Code sessions in cmux that are waiting on you, and jump to one."""
    if eod:
        close_out()
        return
    if show_morning:
        click.echo(morning(datetime.now(UTC), shutil.get_terminal_size().columns))
        return
    if show_brief:
        from lib import brief, gcal

        now = datetime.now().astimezone()
        facts = brief.calendar_facts(gcal.fetch_events(now), now)
        click.echo("Writing today's brief…", err=True)
        click.echo(brief.write(f"{facts}\n\n{click.unstyle(morning(now, 200))}"))
        return
    if purging:
        purge()
        return
    cards, runway, wakes = _load(), _runway(), _wakes()
    width = shutil.get_terminal_size().columns

    def page(footer: bool) -> str:
        now = datetime.now(UTC)
        timer = countdown.current()
        return render(cards, now, width, footer, runway, load_cast(), timer, wakes)

    if once or not (sys.stdin.isatty() and sys.stdout.isatty()):
        click.echo(page(footer=False))
        return
    while True:
        click.clear()
        click.echo(page(footer=True))
        try:
            key = click.getchar()
        except (KeyboardInterrupt, EOFError):
            return
        if key in ("q", "Q", "\x1b"):
            return
        if key in ("r", "R"):
            cards, runway, wakes = _load(), _runway(), _wakes()
        elif key in ("x", "X") and wakes:
            park.clear_wake(wakes.pop(0), "dismissed", datetime.now().astimezone())
        elif len(key) == 1 and key in "123456789" and int(key) <= len(wakes):
            item = wakes[int(key) - 1]
            click.echo(open_item(item))
            park.clear_wake(item, "opened", datetime.now().astimezone())
            return
        elif key in ("s", "S", "f", "F"):
            kind: countdown.Kind = "SWEEP" if key in "sS" else "FOCUS"
            start_countdown(kind, countdown.DEFAULT_MIN[kind])
        elif len(key) == 1 and key in "123456789" and int(key) <= len(wakes) + len(cards):
            card = cards[int(key) - len(wakes) - 1]
            try:
                jump(card.workspace_ref, card.surface_ref)
            except CmuxError as exc:
                raise click.ClickException(f"jump failed: {exc}") from exc
            countdown.log(
                "jump",
                datetime.now().astimezone(),
                title=card.title,
                client=card.client,
                session=card.session_id,
            )
            return


if __name__ == "__main__":
    cli()
