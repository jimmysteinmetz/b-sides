"""The cast: one small figure per waiting session, from the day's theme.

Every figure is 7 wide by 8 tall, drawn feet-down so it stands on the ground row.
'.' is transparent; any other character is a key in `sprites.PALETTE`.
Your own casts go in `~/.busybar/characters.json` (see the README) and replace these.
"""

from __future__ import annotations

import json
import zlib
from datetime import date
from pathlib import Path

from lib.busybar.sprites import PALETTE, rows

FIGURE_W = 7
FIGURE_H = 8

BOTS = {
    "BLIP": """
...S...
..SSS..
.BBBBB.
.BEBEB.
.BBBBB.
SBBBBBS
.B...B.
.S...S.
""",
    "BOOP": """
..E.E..
...R...
.RRRRR.
.RCRCR.
.RRRRR.
.RRRRR.
..R.R..
.SS.SS.
""",
    "ZIP": """
.......
.VVVVV.
VVEVEVV
VVVVVVV
.VSSSV.
.VVVVV.
.V...V.
VV...VV
""",
    "ZAP": """
...C...
...S...
..TTT..
.TTCTT.
.TTTTT.
TTTTTTT
..T.T..
.TT.TT.
""",
}

CRITTERS = {
    "CAT": """
.N...N.
.NN.NN.
.NNNNN.
.NENEN.
.NNPNN.
..NNN..
.NNNNN.
.N.N.N.
""",
    "FROG": """
.......
.GG.GG.
GEGGGEG
GGGGGGG
.GRRRG.
..GGG..
.GGGGG.
GG...GG
""",
    "OWL": """
.N...N.
.NNNNN.
NWENEWN
NNNYNNN
NTTTTTN
NTTTTTN
.NNNNN.
..Y.Y..
""",
    "BUNNY": """
.S...S.
.SP.PS.
.S...S.
.SSSSS.
.SESES.
.SSPSS.
.SSSSS.
.SS.SS.
""",
}

PRIVATE = Path.home() / ".busybar" / "characters.json"  # your own casts, kept out of the repo


def load(path: Path = PRIVATE) -> dict[str, dict[str, str]]:
    """Your casts from `path` when it exists, else the generic ones above.

    The file maps theme -> character -> list of 8 rows of 7 palette keys. A bad figure fails
    here, at startup, rather than mid-draw on the panel.
    """
    if not path.exists():
        return {"BOTS": BOTS, "CRITTERS": CRITTERS}
    raw = json.loads(path.read_text())
    themes = {t: {who: "\n".join(art) for who, art in cast.items()} for t, cast in raw.items()}
    for theme, cast in themes.items():
        for who, art in cast.items():
            lines = rows(art)
            if [len(line) for line in lines] != [FIGURE_W] * FIGURE_H:
                raise ValueError(f"{path}: {theme}/{who} must be {FIGURE_H} rows of {FIGURE_W}")
            if unknown := {k for line in lines for k in line} - {"."} - set(PALETTE):
                raise ValueError(f"{path}: {theme}/{who} uses unknown colours {sorted(unknown)}")
    return themes


# One theme per day, in rotation.
THEMES: dict[str, dict[str, str]] = load()


def cast_of(theme: str) -> dict[str, str]:
    """A theme's cast; an unknown theme (say, one since removed from your file) gets the first."""
    return THEMES.get(theme) or next(iter(THEMES.values()))


def theme_for(day: date) -> str:
    """The theme for a date: the themes take turns, one whole day each."""
    names = list(THEMES)
    return names[day.toordinal() % len(names)]


def figure(theme: str, who: str = "") -> str:
    """Sprite art for a character; an unknown name gets the theme's lead."""
    cast = cast_of(theme)
    return cast.get(who) or next(iter(cast.values()))


def display_name(who: str) -> str:
    """A character's name as written for people: "Blip", but "B4"."""
    return who.title() if who.isalpha() else who


def assign(
    theme: str, session_ids: list[str], held: dict[str, str] | None = None
) -> dict[str, str]:
    """Give each waiting session a character, no two alike while the cast lasts.

    A session listed in `held` keeps its character, so nothing on the panel swaps mid-day.
    A newcomer starts from a slot derived from its id and takes the next free one.
    """
    names = list(cast_of(theme))
    out = {s: held[s] for s in session_ids if held and held.get(s) in names}
    for session in sorted(set(session_ids) - set(out)):
        start = zlib.crc32(session.encode()) % len(names)
        order = names[start:] + names[:start]
        out[session] = next((n for n in order if n not in out.values()), order[0])
    return out
