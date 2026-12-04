"""Palette, sprites and fonts for the Busy Bar front panel (72x16).

Everything is ASCII art: '.' is transparent, any other character is a palette key.
Font glyphs use '#', which is replaced by the colour asked for at draw time.
"""

from __future__ import annotations

WIDTH = 72
HEIGHT = 16

# Bright colours on black; the panel is an LED matrix, so black means "off".
PALETTE: dict[str, tuple[int, int, int]] = {
    "K": (0, 0, 0),  # off
    "W": (252, 252, 252),  # white: values
    "G": (56, 208, 72),  # green: the block under the session to open first
    "Z": (184, 112, 48),  # bronze: a floor brick for a session dealt with today
    "z": (112, 64, 24),  # dark bronze: a bronze brick's edge
    "Y": (248, 208, 48),  # gold: the top metal a floor brick reaches
    "y": (168, 116, 8),  # dark gold: a gold brick's edge
    "O": (248, 88, 32),  # orange-red: a call within five minutes, or a source unreadable
    "C": (60, 188, 252),  # cyan: labels, gem
    "P": (248, 120, 248),  # pink: celebration
    "N": (148, 72, 16),  # brown
    "n": (84, 40, 8),  # dark brown
    "D": (72, 80, 96),  # dim: everything during a focus countdown
    "S": (188, 196, 208),  # steel: a silver floor brick, and characters' metal
    "s": (100, 108, 124),  # dark steel: a silver brick's edge
    # Character colours (see characters.py).
    "R": (228, 44, 28),  # red
    "B": (44, 100, 236),  # blue
    "F": (252, 196, 148),  # skin
    "T": (200, 164, 104),  # tan
    "V": (148, 76, 220),  # purple
    "E": (60, 60, 76),  # "black": hair, robes, eyes. Lit, because true black is off.
    # The alligator (scenes.py), the one exception to the calm panel. Red is its eye's alone.
    "A": (72, 128, 28),  # olive body, darker than the start-here green
    "a": (176, 184, 80),  # pale jaw
    "w": (24, 64, 150),  # water
    "b": (70, 130, 230),  # ripple crest
}

GATOR = """
..................AAA...................
.................AYYAA.............AA...
...............AAAAAAAAAAAAAAAAAAAAAAA..
.A..A..A..A..AAAAAAAAAAAAAAAAAAAAAAAAAA.
AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
AAAAAAAAAAAAAAAAAAAWAAWAAWAAWAAWAAWAAWAA
AAAAAAAAAAAAAAAAAAaaaaaaaaaaaaaaaaaaaaa.
"""

GEM = """
..C..
.CWC.
CCCCC
.CCC.
..C..
"""

STAR = """
..P..
.PPP.
PPPPP
.PPP.
.P.P.
"""

# Day shapes for the morning panel.
SHAPE_HEAVY = """
O.O.O.O
OOOOOOO
OOKOKOO
OOOOOOO
OOKKKOO
OOKKKOO
"""

SHAPE_NORMAL = """
...G...
..GGG..
.GGGGG.
GGGGGGG
GGGGGGG
GGGGGGG
"""

SHAPE_OPEN = """
Y..Y..Y
..YYY..
.YYYYY.
YYYYYYY
.YYYYY.
..YYY..
"""

# Units that follow the big number, drawn in the number's colour.
UNIT_M = "...../##.#./#.#.#/#.#.#/#.#.#"
UNIT_H = "#../#../##./#.#/#.#"

# One session dealt with today: a brick laid in the floor, from the right edge inward.
BRICK = """
YYYy
yYYY
"""
# A brick's face and edge colours as it goes up a metal: bronze, silver, gold.
METALS = (("Z", "z"), ("S", "s"), ("Y", "y"))

# The block under the session to open first.
BLOCK = "#######/#######"

# 3x5 font for labels and names.
TINY: dict[str, str] = {
    "A": ".#./#.#/###/#.#/#.#",
    "B": "##./#.#/##./#.#/##.",
    "C": ".##/#../#../#../.##",
    "D": "##./#.#/#.#/#.#/##.",
    "E": "###/#../##./#../###",
    "F": "###/#../##./#../#..",
    "G": ".##/#../#.#/#.#/.##",
    "H": "#.#/#.#/###/#.#/#.#",
    "I": "###/.#./.#./.#./###",
    "J": "..#/..#/..#/#.#/.#.",
    "K": "#.#/#.#/##./#.#/#.#",
    "L": "#../#../#../#../###",
    "M": "#...#/##.##/#.#.#/#...#/#...#",
    "N": "#..#/##.#/#.##/#..#/#..#",
    "O": ".#./#.#/#.#/#.#/.#.",
    "P": "##./#.#/##./#../#..",
    "Q": ".#./#.#/#.#/###/.##",
    "R": "##./#.#/##./#.#/#.#",
    "S": ".##/#../.#./..#/##.",
    "T": "###/.#./.#./.#./.#.",
    "U": "#.#/#.#/#.#/#.#/###",
    "V": "#.#/#.#/#.#/#.#/.#.",
    "W": "#...#/#...#/#.#.#/##.##/#...#",
    "X": "#.#/#.#/.#./#.#/#.#",
    "Y": "#.#/#.#/.#./.#./.#.",
    "Z": "###/..#/.#./#../###",
    "0": "###/#.#/#.#/#.#/###",
    "1": ".#./##./.#./.#./###",
    "2": "##./..#/.#./#../###",
    "3": "##./..#/.#./..#/##.",
    "4": "#.#/#.#/###/..#/..#",
    "5": "###/#../##./..#/##.",
    "6": ".##/#../###/#.#/###",
    "7": "###/..#/.#./.#./.#.",
    "8": "###/#.#/###/#.#/###",
    "9": "###/#.#/###/..#/##.",
    " ": "../../../../..",
    ":": "./#/./#/.",
    "?": "##./..#/.#./.../.#.",
    "!": "#/#/#/./#",
    ".": "././././#",
    "-": ".../.../###/.../...",
    "x": ".../#.#/.#./#.#/...",
}

# 6x7 blocky digits for the numbers that matter.
BIG: dict[str, str] = {
    "0": ".####./##..##/##..##/##..##/##..##/##..##/.####.",
    "1": "..##../.###../..##../..##../..##../..##../.####.",
    "2": ".####./##..##/....##/..###./.##.../##..../######",
    "3": ".####./##..##/....##/..###./....##/##..##/.####.",
    "4": "...##./..###./.#.##./#..##./######/...##./...##.",
    "5": "######/##..../#####./....##/....##/##..##/.####.",
    "6": ".####./##..../#####./##..##/##..##/##..##/.####.",
    "7": "######/....##/...##./..##../..##../..##../..##..",
    "8": ".####./##..##/##..##/.####./##..##/##..##/.####.",
    "9": ".####./##..##/##..##/.#####/....##/....##/.####.",
    ":": "../../##/../##/../..",
    "?": ".####./##..##/....##/..###./..##../....../..##..",
}


def rows(art: str) -> list[str]:
    """Split sprite art into rows, accepting either newlines or '/' separators."""
    return [line for line in art.strip("\n").replace("/", "\n").split("\n")]
