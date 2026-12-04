"""Turn the state of the day into a panel frame.

Layout, left to right: the queue (one character per waiting session, in the order to take
them, with the minutes it needs above its head and a green block under the one to open
first) and, on the right, the number that bounds the current stretch of time. The bottom two
rows are dark apart from that block and a brick for every session dealt with today, which
goes from bronze to silver to gold as the day fills up.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from lib.busybar import characters as cast
from lib.busybar import sprites as art
from lib.busybar.canvas import Canvas, text_width
from lib.busybar.sprites import HEIGHT, WIDTH

HURRY_MIN = 5  # the runway turns orange this close to a call
MAX_SHOWN = 4  # more than this and the queue is drawn as one figure and a number
RIGHT = WIDTH - 2  # last column used by the right-hand zone
FIGURE_Y = HEIGHT - 2 - cast.FIGURE_H
VALUE_Y = 6
BRICK_W = 4  # one floor brick per session dealt with today
FLOOR_MAX = WIDTH // BRICK_W  # this many fill the floor; each one after turns a brick up a metal


@dataclass
class Waiting:
    name: str
    asked: bool  # stopped on a question or permission, as opposed to finished
    age_min: int
    who: str = ""  # character standing in for it; "" is the theme's lead
    takes_min: int | None = None  # hands-on minutes it needs, drawn above the figure
    workspace: str = ""  # cmux workspace it lives in


@dataclass
class Panel:
    waiting: list[Waiting] = field(default_factory=list)  # most urgent first
    working: list[str] = field(default_factory=list)  # characters of sessions still running
    runway_min: int | None = None  # minutes until the next call
    call_left_min: int | None = None  # set while a call is in progress
    countdown: tuple[str, int] | None = None  # ("FOCUS" or "SWEEP", minutes left)
    focus_line: str | None = None  # shown when nothing is waiting
    morning: tuple[str, str] | None = None  # (day shape, first call time) before planning
    closed: bool = False
    cmux_ok: bool = True
    cal_ok: bool = True
    theme: str = ""  # which cast the figures come from; "" is the first
    cleared: int = 0  # sessions dealt with today: one floor brick each
    purge: int | None = None  # items on the park list while the weekly purge is due
    gator: tuple[int, bool] | None = None  # (wakes up, red eye) while an alligator is up

    @property
    def dim(self) -> bool:
        """In a call or a focus countdown the queue and the floor are drawn dim."""
        focusing = self.countdown is not None and self.countdown[0] == "FOCUS"
        return focusing or self.call_left_min is not None

    @property
    def gap_min(self) -> int | None:
        """Minutes until the current stretch ends: the next busy event, or a countdown's end
        when that comes first, as the clock on the right shows. None when neither is known."""
        ends = (self.runway_min, self.countdown[1] if self.countdown else None)
        return min((m for m in ends if m is not None), default=None)

    def fits(self, w: Waiting) -> bool:
        """Whether a session's minutes fit before the stretch ends. Unknown minutes fit."""
        gap = self.gap_min
        return gap is None or w.takes_min is None or w.takes_min <= gap

    def start_here(self) -> int | None:
        """Where in the queue to start: the first session that fits before the stretch ends.

        None when nothing fits, and while the queue is dimmed for a call or a focus countdown.
        """
        if self.dim:
            return None
        return next((i for i, w in enumerate(self.waiting) if self.fits(w)), None)


def render(p: Panel) -> Canvas:
    """Draw one static frame for the given state."""
    c = Canvas()
    if p.closed:
        return c
    _floor(c, p.cleared, p.dim)
    if p.morning and not p.gator:
        _morning(c, *p.morning)
        return c
    if p.gator:  # it takes the queue's place until he clears it
        _gator_still(c, p)
    else:
        _queue(c, p, dim=p.dim)
    _clock(c, p)
    _pilot_light(c)
    return c


def _floor(c: Canvas, cleared: int, dim: bool) -> None:
    """Today's dealt-with sessions as bricks along the bottom, laid from the right edge.

    The first FLOOR_MAX are bronze. Each one after that turns the next brick from the right
    up a metal, bronze to silver and then silver to gold, and a gold floor stays gold.
    """
    for i in range(min(cleared, FLOOR_MAX)):
        metal = min((cleared - 1 - i) // FLOOR_MAX, len(art.METALS) - 1)
        face, edge = ("D", "K") if dim else art.METALS[metal]
        c.blit(art.BRICK, WIDTH - BRICK_W * (i + 1), HEIGHT - 2, {"Y": face, "y": edge})


def _pilot_light(c: Canvas) -> None:
    """With nothing else to show, keep one dim light in the corner: a dark panel means off."""
    if all(k == "K" for row in c.px for k in row):
        c.px[HEIGHT - 1][WIDTH - 1] = "D"


def _figure(c: Canvas, p: Panel, w: Waiting, x: int, dim: bool, first: bool = False) -> None:
    """One character, with the minutes it needs above its head and, under the session to
    open first, a green block.

    The minutes are dim when they will not fit before the stretch ends.
    """
    sprite = cast.figure(p.theme, w.who)
    if dim:
        c.blit(sprite, x, FIGURE_Y, {"*": "D"})
        return
    if first:
        c.blit(art.BLOCK, x, HEIGHT - 2, {"#": "G"})
    c.blit(sprite, x, FIGURE_Y)
    if w.takes_min is not None:
        label = str(w.takes_min) if w.takes_min < 100 else f"{w.takes_min // 60}H"
        c.text(label, x + (cast.FIGURE_W - text_width(label)) // 2, 0, "W" if p.fits(w) else "D")


def _queue(c: Canvas, p: Panel, dim: bool) -> None:
    if not p.cmux_ok:
        c.text("CMUX?", 1, 8, "O")
        return
    if not p.waiting and p.focus_line:
        c.blit(art.GEM, 1, 8, {"*": "D"} if dim else None)
        c.text(p.focus_line[:9], 8, 8, "D" if dim else "W")
        return
    first = p.start_here()
    if len(p.waiting) > MAX_SHOWN:
        # The one to open first stands for the rest; the head of the line if nothing fits.
        _figure(c, p, p.waiting[first or 0], 1, dim, first is not None)
        c.text("x", 10, 9, "D" if dim else "C")
        c.text(str(len(p.waiting)), 14, VALUE_Y, "D" if dim else "W", big=True)
        return
    for i, w in enumerate(p.waiting):
        _figure(c, p, w, 1 + i * 9, dim, i == first)
    if dim:  # in a call or a focus countdown the dim figures are the waiting ones
        return
    # Sessions still working stand to the right as silhouettes: present, nothing to do yet.
    for i, who in enumerate(p.working[: MAX_SHOWN - len(p.waiting)], len(p.waiting)):
        c.blit(cast.figure(p.theme, who), 1 + i * 9, FIGURE_Y, {"*": "D"})


def _clock(c: Canvas, p: Panel) -> None:
    if not p.cal_ok:
        _hud(c, "CAL", None)
        return
    if p.call_left_min is not None:
        label, value, color = "CALL", p.call_left_min, "W"
    elif p.countdown and (p.runway_min is None or p.countdown[1] <= p.runway_min):
        label, value, color = p.countdown[0], p.countdown[1], "W"
    elif p.purge and (p.runway_min is None or p.runway_min > HURRY_MIN):
        _hud(c, "PURGE", str(min(p.purge, 99)))  # a count, not minutes: no unit
        return
    elif p.runway_min is not None:
        label, value = "NEXT", p.runway_min
        color = "O" if p.runway_min <= HURRY_MIN else "W"
    else:
        return
    _hud(c, label, *_span(value), color)


def _span(minutes: int, nearest_hour: bool = False) -> tuple[str, str]:
    """A number and its unit: minutes under 100, whole hours from there (rounded down unless
    `nearest_hour`, so time left is never overstated)."""
    if minutes < 100:
        return str(minutes), art.UNIT_M
    return str((minutes + 30) // 60 if nearest_hour else minutes // 60), art.UNIT_H


def _hud(c: Canvas, label: str, value: str | None, unit: str = "", color: str = "W") -> None:
    """The right-hand zone: a cyan label over a big value; orange and a '?' when unknown."""
    c.text_right(label, RIGHT, 0, "O" if value is None else "C")
    if value is None:
        c.text_right("?", RIGHT, VALUE_Y, "O", big=True)
        return
    right = RIGHT
    if unit:
        unit_x = RIGHT + 1 - len(art.rows(unit)[0])
        c.blit(unit, unit_x, VALUE_Y + 2, {"#": color})
        right = unit_x - 2
    c.text_right(value, right, VALUE_Y, color, big=True)


def _shape(c: Canvas, shape: str) -> None:
    icon = {"HEAVY": art.SHAPE_HEAVY, "OPEN": art.SHAPE_OPEN}.get(shape, art.SHAPE_NORMAL)
    c.blit(icon, 1, 7)
    c.text(shape, 10, 8, "W")


def _morning(c: Canvas, shape: str, first_call: str) -> None:
    _shape(c, shape)
    _hud(c, "FIRST", first_call)


# Wheel views: a turn of the Bar's wheel shows one of these for a few seconds.


def calls_view(starts: list[str] | None) -> Canvas:
    """The rest of today's calls: up to four start times, and how many are left.

    None means the calendar could not be read."""
    c = Canvas()
    if starts is None:
        _hud(c, "CAL", None)
        return c
    for i, start in enumerate(starts[:4]):
        c.text(start, 1 + (i % 2) * 22, 2 + (i // 2) * 6, "W")
    if not starts:
        c.text("NO MORE", 1, 8, "W")
    _hud(c, "LEFT", str(len(starts)))
    return c


def focus_view(blocks: list[int]) -> Canvas:
    """Today's focus countdowns: one gem for each (room for six), and their minutes added up.

    The total stays in minutes, since hours would round an afternoon's work away."""
    c = Canvas()
    c.text("TODAY", 1, 1, "C")
    for i in range(min(len(blocks), 6)):
        c.blit(art.GEM, 1 + i * 7, 8)
    _hud(c, "FOCUS", str(sum(blocks)), art.UNIT_M)
    return c


def day_view(shape: str | None, call_min: int = 0) -> Canvas:
    """The day's shape, and how much of it is calls. None means the calendar is unreadable."""
    c = Canvas()
    if shape is None:
        _hud(c, "CAL", None)
        return c
    _shape(c, shape)
    _hud(c, "CALLS", *_span(call_min, nearest_hour=True))
    return c


def queue_cleared(after: Panel, who: str = "") -> list[Canvas]:
    """One-shot: the last character jumps, a star pops, and the panel settles on `after`."""
    frames = []
    for lift, star in [(0, False), (2, False), (4, True), (5, True), (4, True), (2, False)]:
        c = render(Panel(runway_min=after.runway_min, cal_ok=after.cal_ok, cleared=after.cleared))
        c.blit(cast.figure(after.theme, who), 1, FIGURE_Y - lift)
        if star:
            c.blit(art.STAR, 11, 1)
        frames.append(c)
    return [*frames, render(after)]


def time_up(p: Panel) -> list[Canvas]:
    """One-shot: the countdown reaches zero and flashes twice before the panel moves on."""
    kind = p.countdown[0] if p.countdown else "SWEEP"
    zero = Panel(waiting=p.waiting, countdown=(kind, 0), cleared=p.cleared, theme=p.theme)
    lit, dark = render(zero), render(Panel(waiting=p.waiting, cleared=p.cleared, theme=p.theme))
    after = Panel(waiting=p.waiting, runway_min=p.runway_min, cleared=p.cleared, theme=p.theme)
    return [lit, dark, lit, dark, lit, render(after)]


def lights_out(theme: str = "", who: str = "") -> list[Canvas]:
    """One-shot for the end-of-day close-out: a character dozes off, then the panel goes dark."""
    frames = []
    for zs in (1, 2, 3):
        c = Canvas()
        c.blit(cast.figure(theme, who), 1, FIGURE_Y, {"*": "D"})
        for i in range(zs):
            c.text("Z", 10 + i * 5, 8 - i * 3, "D")
        frames.append(c)
    return [*frames, Canvas()]


# The alligator (plan decisions P10-P12): a parked item woke with something that needs him.
# The one deliberate exception to the calm panel: it moves, it snaps, and its eye goes red.

WATER_Y = 13  # the surface it rises from; the jaw's lowest row sits just above it
WATER_W = 46  # the water stops short of the clock, except in a lunge
GATOR_UP = 6  # rows of the closed head above the water when fully surfaced
HINGE = 20  # the upper jaw opens in front of the eye


def _head(slope: float = 0.0, red: bool = False) -> list[list[str]]:
    """The head as a grid with 10 spare rows on top; the upper jaw tilts up past HINGE."""
    art_rows = [list(r) for r in art.rows(art.GATOR)]
    h, w, pad = len(art_rows), len(art_rows[0]), 10
    out = [["."] * w for _ in range(h + pad)]
    for x in range(w):
        lift = round((x - HINGE) * slope) if x > HINGE else 0
        for y in range(h - 1):
            out[y + pad - lift][x] = art_rows[y][x]
        out[h - 1 + pad][x] = art_rows[h - 1][x]
        if lift >= 2 and x % 3 == 0 and art_rows[h - 1][x] == "a":
            out[h - 2 + pad][x] = "W"  # lower teeth show once the mouth is open
    return [["R" if k == "Y" and red else k for k in r] for r in out]


def _water(c: Canvas, phase: int, right: int = WATER_W) -> None:
    for x in range(right):
        c.px[WATER_Y][x] = "b" if (x + phase) % 6 == 0 else "w"


def _gator(c: Canvas, x: int, rise: int, slope: float = 0.0, red: bool = False) -> None:
    """Draw the head with its jaw `rise` rows above the water; anything below is hidden."""
    g = _head(slope, red)
    top = WATER_Y - 1 + (GATOR_UP - rise) - (len(g) - 1)
    for dy, row in enumerate(g):
        y = top + dy
        if not 0 <= y < WATER_Y:
            continue
        for dx, k in enumerate(row):
            if k != "." and 0 <= x + dx < WIDTH:
                c.px[y][x + dx] = k


def _gator_still(c: Canvas, p: Panel) -> None:
    """Waiting to be cleared: surfaced and still, with how many are up when more than one.
    In a call or a focus countdown only its eye and brow show, until the stretch ends."""
    count, red = p.gator or (1, False)
    if p.dim:
        for x in range(26):
            c.px[WATER_Y][x] = "w"
        _gator(c, -14, 2, red=red)
        return
    _water(c, 0)
    _gator(c, -2, GATOR_UP, red=red)
    if count > 1:
        c.text(str(count), c.text("x", 1, 0, "C") + 1, 0, "W")


def _bare(p: Panel) -> Canvas:
    """The panel with the queue taken away: clock and floor stay."""
    return render(replace(p, gator=None, waiting=[], working=[], focus_line=None, morning=None))


def _jolt(c: Canvas) -> Canvas:
    out = Canvas()
    for y in range(HEIGHT - 1, 0, -1):
        out.px[y] = c.px[y - 1][:]
    return out


Shot = tuple[list[Canvas], list[float], int | None]  # frames, seconds held, sound's frame


def gator_enters(p: Panel) -> Shot:
    """One-shot for a new wake: it surfaces on the left and snaps twice. The sound goes with
    the first snap shut. Ends on `render(p)`, so `p.gator` should be set."""
    frames, holds = [_bare(p)], [0.7]
    for i, rise in enumerate([0, 1, 2, 2, 3, 4, 5, GATOR_UP]):
        c = _bare(p)
        _water(c, i)
        if rise:
            _gator(c, -2, rise)
        frames.append(c)
        holds.append(0.26 if rise in (1, 2) else 0.14)
    for i, slope in enumerate([0, 0.22, 0.32, 0, 0.32, 0]):
        c = _bare(p)
        _water(c, 9 + i)
        _gator(c, -2, GATOR_UP, slope)
        frames.append(c)
        holds.append(0.09 if slope == 0 and i else 0.16)
    return [*frames, render(p)], [*holds, 0.0], 12


def gator_returns(p: Panel) -> Shot:
    """One-shot when a wake is still unhandled after ten minutes: silent and vicious. A
    longer lunge with its jaws wide, three snaps that jolt the frame, and a red eye."""
    frames: list[Canvas] = []
    holds: list[float] = []

    def add(c: Canvas, hold: float) -> None:
        frames.append(c)
        holds.append(hold)

    for i, rise in enumerate([2, 4, GATOR_UP]):
        c = _bare(p)
        _water(c, i)
        _gator(c, -2, rise, red=True)
        add(c, 0.09)
    for i, x in enumerate([1, 4, 7, 9]):  # the lunge, jaws opening wide
        c = _bare(p)
        _water(c, i, right=WIDTH)
        _gator(c, x, GATOR_UP, 0.12 * (i + 1), red=True)
        add(c, 0.07)
    for i in range(3):
        c = _bare(p)
        _water(c, i, right=WIDTH)
        _gator(c, 9, GATOR_UP, 0.5, red=True)
        add(c, 0.15)
        c = _bare(p)
        _water(c, i, right=WIDTH)
        _gator(c, 9, GATOR_UP, red=True)
        add(_jolt(c), 0.07)
        add(c, 0.11)
    for x in (6, 3, 0):
        c = _bare(p)
        _water(c, 0)
        _gator(c, x, GATOR_UP, red=True)
        add(c, 0.12)
    return [*frames, render(p)], [*holds, 0.0], None
