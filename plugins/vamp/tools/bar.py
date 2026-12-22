"""Busy Bar front panel: draw the live state on the device, in a terminal, or as a preview."""

from __future__ import annotations

import fcntl
import json
import signal
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

import click
from busylib.features.input_events import (
    ButtonEvent,
    EncoderEvent,
    InputEvent,
    SelectorEvent,
)

# Allow imports from repo root
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import closeout, countdown, park
from lib.busybar.canvas import Canvas
from lib.busybar.characters import THEMES, assign, display_name, figure, theme_for
from lib.busybar.scenes import (
    FIGURE_Y,
    Panel,
    Shot,
    Waiting,
    calls_view,
    day_view,
    focus_view,
    gator_enters,
    gator_returns,
    lights_out,
    queue_cleared,
    render,
    time_up,
)
from lib.busybar.sprites import PALETTE
from tools.park import open_item

TICK_S = 10  # how often the daemon re-reads cmux
CALENDAR_S = 300  # how often it re-reads the calendar
PILL = "bar"  # key of the sidebar pill this tool owns on each cmux workspace
CAST_FILE = Path.home() / ".busybar" / "cast.json"  # who plays which session, across restarts
PAGE_TEMPLATE = Path(__file__).resolve().parent.parent / "preview" / "template.html"
LOCK_FILE = Path.home() / ".busybar" / "daemon.lock"  # one daemon draws at a time
FOCUS_LINE_FILE = Path.home() / ".busybar" / "focus-line.json"  # today's focus, set by hand
CLEARED_FILE = Path.home() / ".busybar" / "cleared.json"  # sessions dealt with today: the floor
LEFT_CALL_FILE = Path.home() / ".busybar" / "left-call.json"  # when Back last ended a call early
VIEWS = ("QUEUE", "CALLS", "FOCUS", "DAY")  # the order a turn of the Bar's wheel steps through
VIEW_S = 15  # a wheel view goes back to the queue this long after the last turn

_QUEUE = [
    Waiting("API SPEC", asked=True, age_min=22, who="BLIP", takes_min=2),
    Waiting("DOCS", asked=True, age_min=6, who="BOOP", takes_min=10),
    Waiting("INFRA", asked=False, age_min=3, who="ZIP", takes_min=30),
]


def lineup(theme: str) -> Canvas:
    """A theme's whole cast in a row, for the preview only."""
    c = render(Panel())
    for i, name in enumerate(THEMES[theme]):
        c.blit(figure(theme, name), i * 9, FIGURE_Y)
    return c


def gallery() -> list[tuple[str, str, str, list[Canvas]]]:
    """Every panel state as (slug, title, note, frames). More than one frame is a one-shot."""

    def still(p: Panel) -> list[Canvas]:
        return [render(p)]

    return [
        (
            "open",
            "Open time",
            "One character per waiting session, in the order to take them, with the minutes "
            "it needs from you above its head. The green block marks the one to open first. "
            "Each brick is a session you have already dealt with today.",
            still(Panel(waiting=_QUEUE, runway_min=47, cleared=5)),
        ),
        (
            "tight",
            "Not everything fits",
            "A number goes dim when that session will not fit before the next call, and the "
            "green block moves to the first one that does.",
            still(Panel(waiting=[_QUEUE[1], _QUEUE[0], _QUEUE[2]], runway_min=8, cleared=5)),
        ),
        (
            "working",
            "Agents still working",
            "A grey figure is a session that is running and needs nothing from you yet. "
            "The same character lights up when it finishes or asks.",
            still(Panel(waiting=_QUEUE[1:2], working=["ZAP", "CAT"], runway_min=47)),
        ),
        (
            "empty",
            "Nothing waiting",
            "The gem marks today's focus line.",
            still(Panel(focus_line="ESTIMATE", runway_min=47, cleared=8)),
        ),
        (
            "hurry",
            "Five minutes before a call",
            "The number turns orange once, and with nothing that fits there is no green "
            "block. That is the cue to park.",
            still(Panel(waiting=_QUEUE[1:], runway_min=4, cleared=5)),
        ),
        (
            "in-call",
            "In a call",
            "Minutes left in the call. The queue and the floor are dimmed. Back ends it early.",
            still(Panel(waiting=_QUEUE, call_left_min=18, cleared=5)),
        ),
        (
            "sweep",
            "Queue sweep countdown",
            "A short timebox for clearing the queue. The green block and the numbers measure "
            "against the end of the sweep when it comes before the next call.",
            still(Panel(waiting=_QUEUE, countdown=("SWEEP", 18), runway_min=47, cleared=5)),
        ),
        (
            "focus",
            "Focus countdown",
            "The queue stays visible but dim: no green block, no numbers, nothing orange "
            "until it ends.",
            still(Panel(waiting=_QUEUE[:2], countdown=("FOCUS", 52), runway_min=130, cleared=5)),
        ),
        (
            "many",
            "More than four waiting",
            "The row becomes the one to open first and a number. Long gaps show hours.",
            still(Panel(waiting=_QUEUE * 2 + _QUEUE[:1], runway_min=130, cleared=5)),
        ),
        (
            "floor",
            "Today's floor",
            "Every session you deal with (answered, read or closed) lays a bronze brick, from "
            "the right edge inward. Once 18 fill the floor, each one turns the next brick "
            "silver, then gold. The floor starts empty each morning.",
            still(Panel(waiting=_QUEUE[:1], runway_min=47, cleared=45)),
        ),
        (
            "purge",
            "Friday: the purge is due",
            "On Friday once the last call is over, the clock gives way to how many items are on "
            "the park list, until you run vamp purge. A skipped purge asks again on Monday "
            "morning, once. Five minutes before a busy event the orange clock comes back.",
            still(Panel(waiting=_QUEUE[:1], runway_min=95, cleared=9, purge=23)),
        ),
        (
            "idle",
            "Nothing to show",
            "Nothing waiting or running, no focus line and no more calls today. One grey light "
            "stays on in the corner, so a dark panel still means the daemon is off.",
            still(Panel()),
        ),
        (
            "morning-heavy",
            "Morning, heavy day",
            "Day shape and first call, until you set a focus line.",
            still(Panel(morning=("HEAVY", "9:30"))),
        ),
        (
            "morning-open",
            "Morning, open day",
            "",
            still(Panel(morning=("OPEN", "1:00"))),
        ),
        (
            "no-calendar",
            "Calendar unreadable",
            "A question mark instead of a stale number.",
            still(Panel(waiting=_QUEUE, cal_ok=False)),
        ),
        (
            "no-cmux",
            "cmux unreadable",
            "",
            still(Panel(cmux_ok=False, runway_min=12)),
        ),
        (
            "view-calls",
            "Wheel: the rest of today's calls",
            "Turn the wheel to step through three views; each goes back to the queue after "
            "15 seconds. This one: when the calls still to come start, and how many there are.",
            [calls_view(["10:30", "1:00", "2:30"])],
        ),
        (
            "view-focus",
            "Wheel: today's focus",
            "One gem per focus countdown today, and their minutes added up.",
            [focus_view([60, 45])],
        ),
        (
            "view-day",
            "Wheel: the day's shape",
            "Heavy, normal or open, and the hours of calls in it.",
            [day_view("HEAVY", 264)],
        ),
        (
            "gator",
            "A wake that needs you",
            "A parked session's thread moved with something only you can deal with: the reply "
            "you were waiting for, something only you can do, or a teammate blocked. The "
            "alligator takes the queue's place until you clear it. Start opens the session, "
            "Back dismisses it; after two hours ignored it steps down to a card in the queue.",
            still(Panel(runway_min=25, cleared=7, gator=(1, False))),
        ),
        (
            "gator-stacked",
            "Three wakes up",
            "It stands for the most urgent; the count is how many are up. Clearing one shows "
            "the next, still.",
            still(Panel(runway_min=25, cleared=7, gator=(3, False))),
        ),
        (
            "gator-red",
            "After it has had to come back",
            "Red is used for nothing else on the panel.",
            still(Panel(runway_min=25, cleared=7, gator=(1, True))),
        ),
        (
            "gator-call",
            "A wake during a call or focus countdown",
            "Tiny, silent and still. The full entrance plays when the call or countdown ends.",
            still(Panel(waiting=_QUEUE, call_left_min=18, cleared=7, gator=(1, False))),
        ),
        (
            "gator-enters",
            "One-shot: a wake comes in",
            "Surfaces on the left and snaps twice, with one short snap from the Bar's speaker.",
            gator_enters(Panel(runway_min=25, cleared=7, gator=(1, False)))[0],
        ),
        (
            "gator-returns",
            "One-shot: still unhandled ten minutes on",
            "Up to twice more, silent: a longer lunge, jaws wide, three snaps that jolt the "
            "frame, and a red eye that stays.",
            gator_returns(Panel(runway_min=25, cleared=7, gator=(1, True)))[0],
        ),
        (
            "queue-cleared",
            "One-shot: queue cleared",
            "Plays once when the last waiting session is handled.",
            queue_cleared(Panel(focus_line="ESTIMATE", runway_min=47, cleared=6), who="ZIP"),
        ),
        (
            "time-up",
            "One-shot: countdown ended",
            "Two flashes, then back to the time until the next call.",
            time_up(Panel(waiting=_QUEUE[:2], countdown=("SWEEP", 0), runway_min=30, cleared=5)),
        ),
        (
            "lights-out",
            "One-shot: end-of-day close-out",
            "Then the panel stays dark until morning.",
            lights_out(),
        ),
        *(
            (
                "cast-" + theme.lower().replace(" ", "-"),
                theme.title(),
                ", ".join(display_name(name) for name in cast),
                [lineup(theme)],
            )
            for theme, cast in THEMES.items()
        ),
    ]


def current_panel(
    now: datetime,
    held: dict[str, str] | None = None,
    fetch_events: Callable[[datetime], list[dict]] | None = None,
) -> tuple[Panel, str]:
    """Build the panel from live cmux and calendar state, with a one-line description.

    `held` is the character each session already has; it is updated in place, so passing
    the same dict on every call keeps a session's character from the moment it starts
    working until it has been dealt with.
    """
    from lib import cmux, gcal, handoff

    panel = Panel(
        theme=theme_for(now.date()), focus_line=load_focus_line(now), cleared=load_cleared(now)
    )
    notes = [f"{panel.theme.title()} day", f"{panel.cleared} cleared today"]
    cd = countdown.current()
    if cd and not cd.over(now):
        panel.countdown = (cd.kind, cd.left_min(now))
        notes.append(f"{cd.kind.lower()} {cd.left_min(now)}m left")
    try:
        cards, working = handoff.load_sessions()
        who = assign(panel.theme, [s.session_id for s in (*cards, *working)], held)
        if held is not None:
            held.clear()
            held.update(who)
        panel.working = [who[s.session_id] for s in working]
        panel.waiting = [
            Waiting(
                c.title,
                c.state == "asked",
                int((now - c.since).total_seconds() // 60),
                who[c.session_id],
                c.minutes,
                c.workspace_ref,
            )
            for c in cards
        ]
        notes.append(f"{len(cards)} waiting, {len(working)} working")
    except cmux.CmuxError as exc:
        panel.cmux_ok = False
        notes.append(f"cmux unreadable ({exc})")
    calls_over = False
    try:
        events = (fetch_events or gcal.fetch_events)(now)
        day = gcal.summarize(events, now, load_left_call())
        panel.runway_min, panel.call_left_min = day.runway_min, day.call_left_min
        calls_over = day.call_left_min is None and not gcal.calls_ahead(events, now)
        notes.append(f"{day.shape.lower()} day, {day.meeting_hours:.1f}h of calls")
        if day.call_left_min is not None:
            notes.append(f"in a call for {day.call_left_min}m more")
        notes.append(
            f"next busy in {day.runway_min}m" if day.runway_min is not None else "nothing else"
        )
    except Exception as exc:  # any calendar failure shows as CAL? rather than a stale number
        panel.cal_ok = False
        notes.append(f"calendar unreadable ({type(exc).__name__})")
    items = park.load()
    if park.purge_due(now, park.last_purge(), calls_over) and items:
        panel.purge = len(items)
        notes.append(f"purge due, {len(items)} parked")
    if up := set_gator(panel, items):
        notes.append(f"alligator up for {up}")
    return panel, ", ".join(notes)


def set_gator(panel: Panel, items: list[dict]) -> int:
    """Put the alligator on the panel when a wake needs him: how many are up, and whether the
    one it shows has had to come back. Returns how many are up."""
    up = park.gators(items)
    panel.gator = (len(up), up[0]["woke"].get("repeats", 0) > 0) if up else None
    return len(up)


def answer_gator(start: bool, now: datetime) -> str:
    """The alligator's buttons: Start opens the item it shows and switches to it, Back
    dismisses it. Either way the wake comes off and the outcome is logged."""
    from lib import cmux

    up = park.gators(park.load())
    if not up:
        return "No alligator up."
    item = up[0]
    if start:
        try:
            said = open_item(item)
        except (click.ClickException, cmux.CmuxError) as exc:
            return f"Could not open {item['id']}: {exc}"  # the wake stays up
    park.clear_wake(item, "opened" if start else "dismissed", now)
    return said if start else f"Dismissed {item['id']}."


def load_focus_line(now: datetime) -> str | None:
    """Today's focus line, or None if none was set today."""
    try:
        saved = json.loads(FOCUS_LINE_FILE.read_text())
        return saved["text"] if saved["date"] == now.date().isoformat() else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def load_left_call() -> datetime | None:
    """When he last left a call early with Back, or None."""
    try:
        return datetime.fromisoformat(json.loads(LEFT_CALL_FILE.read_text())["at"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def load_cleared(now: datetime) -> int:
    """How many waiting sessions have been dealt with today: the floor's bricks."""
    try:
        saved = json.loads(CLEARED_FILE.read_text())
        return int(saved["count"]) if saved["date"] == now.date().isoformat() else 0
    except (OSError, ValueError, KeyError, TypeError):
        return 0


def add_cleared(now: datetime, n: int) -> int:
    """Count `n` more sessions dealt with today, and return today's total."""
    total = load_cleared(now) + n
    CLEARED_FILE.parent.mkdir(exist_ok=True)
    CLEARED_FILE.write_text(json.dumps({"date": now.date().isoformat(), "count": total}))
    return total


def dealt_with(before: Panel | None, after: Panel) -> int:
    """How many sessions left the queue between two reads: answered, read or closed.

    Characters stand in for sessions, since each keeps its own until it has been dealt with.
    Nothing counts across an unreadable cmux, which would otherwise look like an empty queue.
    """
    if before is None or not (before.cmux_ok and after.cmux_ok):
        return 0
    return len({w.who for w in before.waiting} - {w.who for w in after.waiting})


@click.group()
def cli() -> None:
    """Busy Bar front panel tools."""


@cli.command()
def show() -> None:
    """Draw the panel for right now in this terminal."""
    # The machine's own zone, not a fixed one: the panel shows wall-clock time where you are.
    panel, description = current_panel(datetime.now().astimezone())
    click.echo(render(panel).to_ansi())
    click.echo(description)


def every(
    seconds: float, fetch: Callable[[datetime], list[dict]]
) -> Callable[[datetime], list[dict]]:
    """Wrap `fetch` so it runs at most once per `seconds` and once per day.

    Between runs the last result is repeated, and so is the last error: a calendar that
    cannot be read is retried on the same schedule, not on every tick.
    """
    last: dict = {}

    def cached(now: datetime) -> list[dict]:
        stale = not last or time.monotonic() - last["at"] >= seconds
        if stale or last["day"] != now.date():
            last.update(at=time.monotonic(), day=now.date(), events=None, error=None)
            try:
                last["events"] = fetch(now)
            except Exception as exc:
                last["error"] = exc
        if last["error"]:
            raise last["error"]
        return last["events"]

    return cached


def hold_lock(path: Path, wait: bool = True):
    """Take the daemon lock and return the open file that holds it; keep it open to keep it.

    With `wait`, block until whoever has it lets go: a second daemon (say, the launchd one
    while a cmux-tab one runs) then takes over the moment the first stops. Without it, raise
    BlockingIOError straight away.
    """
    path.parent.mkdir(exist_ok=True)
    handle = path.open("w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        if not wait:
            handle.close()
            raise
        click.echo("Another bar daemon is drawing; waiting for it to stop.", err=True)
        fcntl.flock(handle, fcntl.LOCK_EX)
    return handle


def serve_page() -> None:
    """The vamp page, on a thread beside the drawing. Whatever goes wrong with it is one line in
    the log and never stops the Bar. Imported here, since the page's imports reach this module."""
    try:
        from tools import page

        page.serve()
    except Exception as exc:
        click.echo(f"The vamp page is not running: {exc}", err=True)


def load_cast() -> dict[str, str]:
    """Each session's character as the daemon last saved it, so a restart does not recast."""
    try:
        cast = json.loads(CAST_FILE.read_text())
    except (OSError, ValueError):
        return {}
    return cast if isinstance(cast, dict) else {}


def pills(panel: Panel) -> dict[str, tuple[str, str]]:
    """The sidebar pill each cmux workspace should carry: (text, colour).

    The text names the characters standing in for that workspace's waiting sessions, in
    queue order. The workspace holding the session to open first is green, like that
    session's block on the Bar; the rest are grey.
    """
    first = panel.start_here()
    lead = panel.waiting[first].workspace if first is not None else ""
    names: dict[str, list[str]] = {}
    for w in panel.waiting:
        if w.workspace:
            names.setdefault(w.workspace, []).append(display_name(w.who))
    hex_of = {key: "#{:02x}{:02x}{:02x}".format(*PALETTE[key]) for key in ("G", "D")}
    return {
        ref: (" · ".join(who), hex_of["G" if ref == lead else "D"]) for ref, who in names.items()
    }


def sync_pills(
    want: dict[str, tuple[str, str]], shown: dict[str, tuple[str, str]] | None
) -> dict[str, tuple[str, str]]:
    """Make cmux's sidebar match `want`, touching only workspaces whose pill changed.

    `shown` is what the last call left there. None means nothing is known yet, so every
    workspace is cleared first in case an earlier run left pills behind.
    """
    from lib import cmux

    if shown is None:
        shown = dict.fromkeys(cmux.workspace_refs(), ("", ""))
    for ref in shown.keys() - want.keys():
        try:
            cmux.clear_status(ref, PILL)
        except cmux.CmuxError:
            pass  # the workspace has been closed, and its pill with it
    for ref, pill in want.items():
        if shown.get(ref) != pill:
            cmux.set_status(ref, PILL, *pill)
    return want


@cli.command()
def push() -> None:
    """Draw the panel for right now on the Bar, once. It goes dark after three minutes."""
    from lib.busybar.device import Device, DeviceError

    panel, description = current_panel(datetime.now().astimezone())
    try:
        Device().show(render(panel))
    except DeviceError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(description)


def start_countdown(kind: countdown.Kind, minutes: int) -> str:
    """Start a countdown and return a line saying when it ends; shared with the queue's keys."""
    cd = countdown.start(kind, minutes, datetime.now().astimezone())
    return f"{kind.title()} for {minutes}m, until {cd.end:%H:%M}. Do Not Disturb is on."


@cli.command()
@click.argument("minutes", default=countdown.DEFAULT_MIN["SWEEP"], type=click.IntRange(1, 240))
def sweep(minutes: int) -> None:
    """Start a queue sweep countdown (default 20 minutes) with Do Not Disturb on."""
    click.echo(start_countdown("SWEEP", minutes))


@cli.command()
@click.argument("minutes", default=countdown.DEFAULT_MIN["FOCUS"], type=click.IntRange(1, 240))
def focus(minutes: int) -> None:
    """Start a focus countdown (default 60 minutes): the queue goes dim, Do Not Disturb on."""
    click.echo(start_countdown("FOCUS", minutes))


@cli.command()
def cancel() -> None:
    """Stop the running countdown and turn Do Not Disturb off."""
    cd = countdown.finish(datetime.now().astimezone(), cancelled=True)
    click.echo(f"{cd.kind.title()} cancelled." if cd else "No countdown is running.")


@cli.command("focus-line")
@click.argument("text", required=False)
def focus_line(text: str | None) -> None:
    """Set today's focus line, shown on the Bar when nothing is waiting. No TEXT clears it."""
    if not text:
        FOCUS_LINE_FILE.unlink(missing_ok=True)
        click.echo("Focus line cleared.")
        return
    FOCUS_LINE_FILE.parent.mkdir(exist_ok=True)
    today = datetime.now().astimezone().date().isoformat()
    FOCUS_LINE_FILE.write_text(json.dumps({"date": today, "text": text}))
    if len(text) > 9:
        click.echo(f"The Bar has room for 9 characters and will show {text[:9].upper()!r}.")
    click.echo("Focus line set for today.")


@dataclass
class Dial:
    """What the Bar's own controls have asked for: the view on show, and the switch."""

    selector: str = "custom"  # unknown until it first moves; CUSTOM is where it lives
    view: str = "QUEUE"
    until: float = 0.0  # when a wheel view goes back to the queue, on the monotonic clock

    def shown(self, at: float) -> str:
        if self.view != "QUEUE" and at >= self.until:
            self.view = "QUEUE"
        return self.view


def apply_input(
    event: InputEvent, dial: Dial, at: float, gator: bool = False, in_call: bool = False
) -> bool:
    """Act on one press, turn or switch move; True when the panel's state should be read
    again at once. Start begins a sweep, a wheel press a focus countdown, Back cancels one,
    or with none running ends a call he left early (`in_call`); a turn steps through the
    views. While the alligator is up (`gator`), Start opens what it stands for and Back
    dismisses it. Outside CUSTOM the Bar's own screens have the controls."""
    if isinstance(event, SelectorEvent):
        dial.selector = event.position
        return event.position == "custom"
    if dial.selector != "custom":
        return False
    if isinstance(event, EncoderEvent):
        dial.view = VIEWS[(VIEWS.index(dial.view) + event.delta) % len(VIEWS)]
        dial.until = at + VIEW_S
        return False
    if not event.is_press:
        return False
    dial.view = "QUEUE"
    if gator and event.button in ("start", "back"):
        click.echo(answer_gator(event.button == "start", datetime.now().astimezone()), err=True)
    elif event.button == "back":
        now = datetime.now().astimezone()
        if countdown.finish(now, cancelled=True) is None and in_call:
            LEFT_CALL_FILE.parent.mkdir(exist_ok=True)
            LEFT_CALL_FILE.write_text(json.dumps({"at": now.isoformat()}))
    else:
        kind: countdown.Kind = "SWEEP" if event.button == "start" else "FOCUS"
        start_countdown(kind, countdown.DEFAULT_MIN[kind])
    return True


def view_frame(view: str, now: datetime, fetch_events: Callable[[datetime], list[dict]]) -> Canvas:
    """The frame for a wheel view, from the log and the (cached) calendar."""
    from lib import gcal

    if view == "FOCUS":
        return focus_view(countdown.focus_today(now))
    try:
        events = fetch_events(now)
    except Exception:  # shown as CAL ? like the main panel
        return calls_view(None) if view == "CALLS" else day_view(None)
    if view == "CALLS":
        return calls_view([gcal.clock(t) for t in gcal.calls_ahead(events, now)])
    day = gcal.summarize(events, now)
    return day_view(day.shape, round(day.meeting_hours * 60))


def play_gator(device, shot: Shot) -> None:
    """Play an alligator one-shot, with the snap from the Bar's speaker on its frame. A snap
    that fails is logged and the frames play on: the sound is a cue, the panel is the news."""
    from lib.busybar.device import DeviceError

    frames, holds, sound = shot
    cut = len(frames) if sound is None else sound
    device.play(frames[:cut], holds[:cut])
    if sound is not None:
        try:
            device.snap()
        except DeviceError as exc:
            click.echo(f"No snap: {exc}", err=True)
    device.play(frames[cut:], holds[cut:])


@cli.command()
def daemon() -> None:
    """Keep the Bar's front panel and cmux's sidebar pills current until stopped."""
    from lib import cmux, gcal
    from lib.busybar.controls import Controls
    from lib.busybar.device import Device, DeviceError

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # so a plain kill also cleans up
    lock = hold_lock(LOCK_FILE)  # noqa: F841  held for as long as this process runs
    threading.Thread(target=serve_page, daemon=True).start()
    device, held = Device(), load_cast()
    saved = dict(held)
    fetch_events = every(CALENDAR_S, gcal.fetch_events)
    controls, dial, awake = Controls(), Dial(), countdown.Awake()
    panel: Panel | None = None
    due = 0.0  # when cmux and the calendar are next read, on the monotonic clock
    pressed = False  # a button was just pressed, so the next frame is sent even if unchanged
    shown: dict[str, tuple[str, str]] | None = None  # sidebar pills as this run last left them
    trouble: str | None = None  # None until the first attempt, so that one is always logged
    # Closed out: dark until the date changes. Set at start so a restart does not replay it.
    dark = closeout.closed(datetime.now().astimezone().date())
    try:
        while True:
            now = datetime.now().astimezone()
            one_shot: list[Canvas] = []
            gator_shot: Shot | None = None
            if time.monotonic() >= due:
                # The daemon is what notices a countdown running out: it logs the end, turns
                # Do Not Disturb off, and plays the one-shot below. While one runs it keeps
                # the Mac awake, since a sleeping Mac stops drawing and the Bar goes dark.
                running = countdown.current()
                ended = running if running and running.over(now) else None
                if ended:
                    countdown.finish(now)
                awake.until(running.end if running and not ended else None, now)
                before = panel
                panel, description = current_panel(now, held, fetch_events)
                if gone := dealt_with(before, panel):  # each one lays a brick in the floor
                    panel.cleared = add_cleared(now, gone)
                if held != saved:
                    CAST_FILE.parent.mkdir(exist_ok=True)
                    CAST_FILE.write_text(json.dumps(held))
                    saved = dict(held)
                if panel.cmux_ok:
                    try:
                        shown = sync_pills(pills(panel), shown)
                    except cmux.CmuxError:
                        pass  # tried again on the next tick
                closed = closeout.closed(now.date())
                # The alligator's clock: a wake's entrance waits out a call or focus countdown.
                items = park.load()
                entrance = None if closed else park.gator_tick(items, now, panel.dim)
                set_gator(panel, items)
                if entrance:
                    gator_shot = (gator_enters if entrance == "enter" else gator_returns)(panel)
                if closed:
                    one_shot = [] if dark else lights_out(panel.theme)
                elif ended:
                    one_shot = time_up(replace(panel, countdown=(ended.kind, 0)))
                elif before and before.waiting and not panel.waiting and panel.cmux_ok:
                    if not panel.gator:  # the alligator has the queue's place
                        one_shot = queue_cleared(panel, before.waiting[0].who)
                dark = closed
                due = time.monotonic() + TICK_S
            view = dial.shown(time.monotonic())
            if dark:
                frame = Canvas()
            elif view == "QUEUE":
                frame = render(panel)
            else:
                frame = view_frame(view, now, fetch_events)
            try:
                if one_shot:
                    device.play(one_shot)
                if gator_shot:
                    play_gator(device, gator_shot)
                device.show(frame, force=pressed)
                now_trouble = ""
            except DeviceError as exc:
                now_trouble = str(exc)
            # Log once when the Bar goes away and once when it is back, not on every tick.
            if now_trouble != trouble:
                click.echo(now_trouble or f"Busy Bar connected: {description}", err=True)
                trouble = now_trouble
            pressed = False
            # Sleep until the next read, a wheel view running out, or a press or turn.
            wake = due if view == "QUEUE" else min(due, dial.until)
            event = controls.get(wake - time.monotonic())
            if isinstance(event, ButtonEvent) and event.is_press and dial.selector == "custom":
                # In CUSTOM the Bar's Back button drops our drawing for its default screen, so
                # put it straight back, before the press's own (slower) work, and once more
                # after it in case the Bar cleared the screen after this first redraw.
                pressed = True
                try:
                    device.show(frame, force=True)
                except DeviceError:
                    pass
            # After close-out the controls do nothing, so no countdown starts on a dark panel.
            up = view == "QUEUE" and panel.gator is not None and not panel.dim
            in_call = panel.call_left_min is not None
            if event and not dark and apply_input(event, dial, time.monotonic(), up, in_call):
                due = 0.0  # read the state again now, so a press shows at once
    finally:
        awake.until(None, datetime.now().astimezone())
        try:
            device.clear()
        except DeviceError:
            pass
        try:
            sync_pills({}, shown or {})
        except cmux.CmuxError:
            pass


@cli.command("calendar-login")
def calendar_login() -> None:
    """Sign in to Google Calendar once, read-only, through this repo's own OAuth client."""
    from lib import auth

    if not auth.CLIENT_FILE.exists():
        raise click.ClickException(
            f"Download a Desktop OAuth client from the Cloud console to {auth.CLIENT_FILE} first."
        )
    click.echo(f"Saved {auth.calendar_login()}")


@cli.command()
@click.argument("out_dir", type=click.Path(file_okay=False, path_type=Path))
@click.option("--scale", default=8, show_default=True, help="Screen pixels per panel pixel.")
def preview(out_dir: Path, scale: int) -> None:
    """Write every panel state to OUT_DIR: PNGs, frames.json, and the preview page."""
    out_dir.mkdir(parents=True, exist_ok=True)
    states = []
    for slug, title, note, frames in gallery():
        for i, frame in enumerate(frames):
            suffix = f"-{i + 1}" if len(frames) > 1 else ""
            (out_dir / f"{slug}{suffix}.png").write_bytes(frame.to_png(scale=scale, gap=1))
        states.append(
            {"slug": slug, "title": title, "note": note, "frames": [f.px for f in frames]}
        )
    palette = {k: "#{:02x}{:02x}{:02x}".format(*rgb) for k, rgb in PALETTE.items()}
    data = json.dumps({"palette": palette, "states": states})
    (out_dir / "frames.json").write_text(data)
    # The page is the template with the frames embedded; it draws them itself.
    (out_dir / "bot-queue-panels.html").write_text(
        PAGE_TEMPLATE.read_text().replace("__DATA__", data)
    )
    click.echo(f"Wrote {len(states)} states to {out_dir}")


if __name__ == "__main__":
    cli()
