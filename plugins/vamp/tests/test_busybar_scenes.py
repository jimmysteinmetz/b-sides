"""Panel rendering: the rules that matter, checked on the pixel grid."""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from datetime import date, timedelta

import pytest

from lib.busybar.canvas import Canvas, text_width
from lib.busybar.characters import FIGURE_H, FIGURE_W, THEMES, assign, theme_for
from lib.busybar.scenes import (
    Panel,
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
from lib.busybar.sprites import BIG, HEIGHT, PALETTE, TINY, WIDTH, rows

ASKED = Waiting("ALPHA", asked=True, age_min=2)
DONE = Waiting("BETA", asked=False, age_min=2)
STALE = Waiting("GAMMA", asked=False, age_min=45)
QUICK = Waiting("DELTA", asked=True, age_min=2, takes_min=2)
TEN = Waiting("EPSILON", asked=True, age_min=30, takes_min=10)
LONG = Waiting("ZETA", asked=False, age_min=2, takes_min=30)


def keys(c: Canvas) -> set[str]:
    return {k for row in c.px for k in row} - {"K"}


def left(c: Canvas) -> set[str]:
    """Colours used in the queue zone, above the ground."""
    return {k for row in c.px[:14] for k in row[:44]} - {"K"}


def block(c: Canvas, slot: int = 0) -> set[str]:
    """Colours of the bottom two rows under the figure in a slot."""
    x = 1 + slot * 9
    return {k for row in c.px[14:] for k in row[x : x + FIGURE_W]}


def slot_lit(c: Canvas, slot: int) -> bool:
    x = 1 + slot * 9
    return any(k != "K" for row in c.px[6:14] for k in row[x : x + FIGURE_W])


def test_frame_is_panel_sized_and_uses_known_colours() -> None:
    c = render(Panel(waiting=[ASKED, DONE, STALE], runway_min=47))
    assert len(c.px) == HEIGHT and all(len(row) == WIDTH for row in c.px)
    assert keys(c) <= set(PALETTE)


def test_glyphs_are_rectangular() -> None:
    for font, height in ((TINY, 5), (BIG, 7)):
        for ch, glyph in font.items():
            lines = rows(glyph)
            assert len(lines) == height, ch
            assert len({len(line) for line in lines}) == 1, ch


def test_only_the_session_to_open_first_stands_on_a_block() -> None:
    c = render(Panel(waiting=[ASKED, DONE, STALE]))
    assert [block(c, i) for i in range(3)] == [{"G"}, {"K"}, {"K"}]


def test_the_block_skips_what_will_not_fit_and_is_gone_when_nothing_does() -> None:
    c = render(Panel(waiting=[TEN, QUICK, LONG], runway_min=8))
    assert [block(c, i) for i in range(3)] == [{"K"}, {"G"}, {"K"}]
    park = render(Panel(waiting=[TEN, LONG], runway_min=4))
    assert block(park, 0) | block(park, 1) == {"K"}


def test_a_sweep_that_ends_first_is_what_has_to_fit() -> None:
    c = render(Panel(waiting=[TEN, QUICK], countdown=("SWEEP", 5), runway_min=47))
    assert [block(c, 0), block(c, 1)] == [{"K"}, {"G"}]
    assert [overhead(c, 0), overhead(c, 1)] == [{"D"}, {"W"}]


def test_waiting_a_long_time_turns_nothing_orange() -> None:
    assert "O" not in keys(render(Panel(waiting=[STALE], runway_min=47)))


def floor(c: Canvas) -> list[str]:
    """The bottom two rows as palette keys."""
    return ["".join(row) for row in c.px[14:]]


def test_the_floor_is_dark_until_sessions_are_dealt_with() -> None:
    assert floor(render(Panel(runway_min=47))) == ["K" * WIDTH] * 2
    assert floor(render(Panel(runway_min=47, cleared=3))) == [
        "K" * 60 + "ZZZz" * 3,
        "K" * 60 + "zZZZ" * 3,
    ]


def metals(cleared: int) -> str:
    """Each brick's face colour, left to right, K where none is laid yet."""
    return floor(render(Panel(runway_min=47, cleared=cleared)))[0][::4]


def test_the_floor_fills_in_bronze_then_turns_silver_then_gold_from_the_right() -> None:
    assert metals(18) == "Z" * 18
    assert metals(19) == "Z" * 17 + "S"
    assert metals(36) == "S" * 18
    assert metals(37) == "S" * 17 + "Y"
    assert floor(render(Panel(runway_min=47, cleared=54))) == ["YYYy" * 18, "yYYY" * 18]
    assert metals(90) == metals(54)  # a gold floor stays gold


def test_the_block_sits_on_the_floor_and_the_floor_dims_with_the_queue() -> None:
    assert block(render(Panel(waiting=[DONE], runway_min=47, cleared=18))) == {"G"}
    for quiet in ({"countdown": ("FOCUS", 40)}, {"call_left_min": 18}):
        for cleared in (3, 27, 45):  # every metal goes grey
            dim = render(Panel(waiting=[DONE], cleared=cleared, **quiet))
            assert set("".join(floor(dim))) == {"K", "D"}


def test_a_live_panel_with_nothing_to_show_keeps_one_dim_light() -> None:
    idle = render(Panel())
    lit = [(y, x) for y, row in enumerate(idle.px) for x, k in enumerate(row) if k != "K"]
    assert lit == [(HEIGHT - 1, WIDTH - 1)] and keys(idle) == {"D"}
    assert render(Panel(runway_min=47)).px[HEIGHT - 1][WIDTH - 1] == "K"


def overhead(c: Canvas, slot: int = 0) -> set[str]:
    """Colours in the label rows above the figure in a slot."""
    x = 1 + slot * 9
    return {k for row in c.px[:5] for k in row[x : x + FIGURE_W]} - {"K"}


def test_minutes_needed_sit_above_each_head_and_nowhere_else() -> None:
    quick = Waiting("ALPHA", asked=True, age_min=2, takes_min=5)
    long = Waiting("BETA", asked=False, age_min=2, takes_min=60)
    c = render(Panel(waiting=[quick, DONE, long]))
    assert [overhead(c, i) for i in range(3)] == [{"W"}, set(), {"W"}]
    assert all(k == "K" for row in c.px[:6] for k in (row[0], row[8], row[9], row[17], row[18]))
    assert c.px[5] == ["K"] * WIDTH  # a clear row between the number and the head


def test_minutes_go_dim_when_they_will_not_fit_before_the_next_call() -> None:
    quick = Waiting("ALPHA", asked=True, age_min=2, takes_min=10)
    long = Waiting("BETA", asked=False, age_min=2, takes_min=30)
    c = render(Panel(waiting=[quick, long], runway_min=12))
    assert [overhead(c, 0), overhead(c, 1)] == [{"W"}, {"D"}]
    exact = render(Panel(waiting=[quick], runway_min=10))
    assert overhead(exact) == {"W"}


def test_more_than_99_minutes_is_shown_in_hours() -> None:
    two_hours = render(Panel(waiting=[Waiting("ALPHA", asked=False, age_min=2, takes_min=120)]))
    typed = Canvas()
    typed.text("2H", 1, 0, "W")
    assert two_hours.px[:5] == typed.px[:5]


def slot(c: Canvas, i: int) -> set[str]:
    """Colours of the figure standing in a slot."""
    x = 1 + i * 9
    return {k for row in c.px[6:14] for k in row[x : x + FIGURE_W]} - {"K"}


def test_working_sessions_stand_to_the_right_as_grey_figures_without_blocks() -> None:
    c = render(Panel(waiting=[DONE], working=["", ""]))
    assert slot(c, 0) != {"D"} and block(c, 0) == {"G"}
    assert slot(c, 1) == slot(c, 2) == {"D"}
    assert block(c, 1) | block(c, 2) == {"K"}  # dark: nothing to do there
    assert overhead(c, 1) == set()
    alone = render(Panel(working=[""]))
    assert slot(alone, 0) == {"D"}


def test_working_sessions_only_take_the_room_that_is_left() -> None:
    c = render(Panel(waiting=[DONE] * 3, working=[""] * 3))
    assert slot(c, 3) == {"D"} and not slot_lit(c, 4)
    collapsed = render(Panel(waiting=[DONE] * 5, working=[""]))
    assert collapsed.to_ascii() == render(Panel(waiting=[DONE] * 5)).to_ascii()
    focus_line = render(Panel(working=[""], focus_line="ESTIMATE"))
    assert focus_line.to_ascii() == render(Panel(focus_line="ESTIMATE")).to_ascii()


def test_working_sessions_are_hidden_while_the_queue_is_dimmed() -> None:
    for quiet in ({"countdown": ("FOCUS", 52)}, {"call_left_min": 18}):
        c = render(Panel(waiting=[DONE], working=[""], **quiet))
        assert slot(c, 0) == {"D"} and not slot_lit(c, 1)


def test_focus_countdown_dims_queue_and_never_shows_orange() -> None:
    timed = Waiting("ALPHA", asked=True, age_min=2, takes_min=5)
    assert overhead(render(Panel(waiting=[timed], countdown=("FOCUS", 52)))) == set()
    c = render(Panel(waiting=[ASKED, STALE], countdown=("FOCUS", 52)))
    assert left(c) == {"D"}
    assert block(c, 0) | block(c, 1) == {"K"}
    assert "O" not in keys(c)


def test_runway_turns_orange_only_inside_five_minutes() -> None:
    assert "O" not in keys(render(Panel(runway_min=6)))
    assert "O" in keys(render(Panel(runway_min=5)))


def test_a_call_sooner_than_the_countdown_wins_the_clock() -> None:
    soon = render(Panel(countdown=("FOCUS", 52), runway_min=10))
    assert soon.to_ascii() == render(Panel(runway_min=10)).to_ascii()


def test_more_than_four_waiting_collapses_to_one_figure_and_a_number() -> None:
    four = render(Panel(waiting=[DONE] * 4))
    five = render(Panel(waiting=[DONE] * 5))
    assert all(slot_lit(four, i) for i in range(4))
    assert slot_lit(five, 0) and not slot_lit(five, 3)
    assert five.to_ascii() != render(Panel(waiting=[DONE] * 6)).to_ascii()  # the numeral


def test_unreadable_sources_show_orange_not_a_stale_value() -> None:
    assert "O" in keys(render(Panel(cal_ok=False, runway_min=47)))
    assert "O" in left(render(Panel(cmux_ok=False, waiting=[DONE])))


def test_closed_panel_is_dark() -> None:
    assert keys(render(Panel(closed=True, waiting=[DONE], runway_min=5))) == set()


def test_one_shots_end_on_the_state_that_follows() -> None:
    after = Panel(focus_line="ESTIMATE", runway_min=47)
    assert queue_cleared(after)[-1].to_ascii() == render(after).to_ascii()
    assert time_up(Panel(countdown=("SWEEP", 0), runway_min=30))[-1].to_ascii() == (
        render(Panel(runway_min=30)).to_ascii()
    )
    assert keys(lights_out()[-1]) == set()


def test_the_countdown_flash_keeps_the_days_cast() -> None:
    blip = Waiting("ALPHA", asked=False, age_min=1, who="BLIP")
    p = Panel(waiting=[blip], countdown=("SWEEP", 0), runway_min=30, theme=list(THEMES)[-1])
    figure = [row[1 : 1 + FIGURE_W] for row in render(replace(p, countdown=None)).px[6:14]]
    assert all([row[1 : 1 + FIGURE_W] for row in f.px[6:14]] == figure for f in time_up(p))


def test_one_shots_keep_the_floor() -> None:
    after = Panel(focus_line="ESTIMATE", runway_min=47, cleared=3)
    assert all(f.px[14:] == render(after).px[14:] for f in queue_cleared(after))
    flashes = time_up(Panel(waiting=[DONE], countdown=("SWEEP", 0), runway_min=30, cleared=3))
    assert all(f.px[14:] == flashes[-1].px[14:] for f in flashes)


def test_text_width_matches_what_is_drawn() -> None:
    c = Canvas()
    end = c.text("NEXT", 0, 0, "C")
    assert end - 1 == text_width("NEXT")
    assert text_width("47", big=True) == 13


def test_every_figure_fits_its_slot_and_uses_known_colours() -> None:
    for theme, cast in THEMES.items():
        assert len(cast) >= 4, theme  # enough for a full row without repeats
        for name, sprite in cast.items():
            lines = rows(sprite)
            assert [len(line) for line in lines] == [FIGURE_W] * FIGURE_H, (theme, name)
            assert {k for line in lines for k in line} - {"."} <= set(PALETTE), (theme, name)


def test_theme_changes_daily_and_every_theme_takes_a_turn() -> None:
    start = date(2026, 1, 5)
    days = [theme_for(start + timedelta(days=n)) for n in range(len(THEMES))]
    assert sorted(days) == sorted(THEMES)


def test_sessions_get_distinct_characters_and_keep_them() -> None:
    theme = next(iter(THEMES))
    first = assign(theme, ["s1", "s2", "s3", "s4"])
    assert len(set(first.values())) == 4
    assert assign(theme, ["s4", "s3", "s2", "s1"]) == first  # order does not matter
    later = assign(theme, ["s2", "s5", "s6"], held=first)
    assert later["s2"] == first["s2"]
    assert len(set(later.values())) == 3
    more = len(THEMES[theme]) + 3  # more sessions than characters
    crowd = assign(theme, [f"s{n}" for n in range(more)])
    assert set(crowd.values()) == set(THEMES[theme])


def test_your_own_casts_load_from_a_file_and_bad_figures_fail_at_load(tmp_path: Path) -> None:
    from lib.busybar.characters import BOTS, load

    assert list(load(tmp_path / "missing.json")) == ["BOTS", "CRITTERS"]
    good = tmp_path / "characters.json"
    good.write_text(json.dumps({"MINE": {"ME": rows(BOTS["BLIP"])}}))
    assert rows(load(good)["MINE"]["ME"]) == rows(BOTS["BLIP"])
    short = tmp_path / "short.json"
    short.write_text(json.dumps({"MINE": {"ME": ["......."]}}))
    with pytest.raises(ValueError, match="8 rows of 7"):
        load(short)
    odd = tmp_path / "odd.json"
    odd.write_text(json.dumps({"MINE": {"ME": ["...!..."] * 8}}))
    with pytest.raises(ValueError, match="unknown colours"):
        load(odd)


def right(c: Canvas) -> list[str]:
    """The right-hand zone: label and value."""
    return ["".join(row[44:]) for row in c.px[:14]]


def test_calls_view_shows_four_start_times_and_counts_every_call_left() -> None:
    four, five = (
        calls_view(["9:00", "10:30", "1:00", "2:30"]),
        calls_view(["9:00", "10:30", "1:00", "2:30", "4:00"]),
    )
    assert [row[:44] for row in four.px] == [row[:44] for row in five.px]  # no room for a fifth
    assert right(four) != right(five)  # but the count has it
    assert left(five) == {"W"}


def test_calls_view_with_none_left_says_so_and_an_unreadable_calendar_is_orange() -> None:
    assert keys(calls_view([])) == {"W", "C"}  # wheel views have no floor
    assert "O" in keys(calls_view(None)) and "W" not in keys(calls_view(None))
    assert "O" in keys(day_view(None))


def test_focus_view_has_a_gem_per_focus_block_and_totals_minutes() -> None:
    c = focus_view([60, 45])
    gems = [c.px[9][3 + i * 7] == "W" for i in range(6)]  # each gem has a white centre
    assert gems == [True, True, False, False, False, False]
    assert right(c) == right(focus_view([105]))  # 105 minutes, not rounded to hours
    assert right(c) != right(focus_view([120]))


def test_day_view_rounds_call_time_to_the_nearest_hour() -> None:
    assert right(day_view("HEAVY", 264)) == right(day_view("HEAVY", 240))  # 4.4h reads 4H
    assert right(day_view("NORMAL", 150)) == right(day_view("NORMAL", 180))  # 2.5h reads 3H
    assert left(day_view("HEAVY", 264)) != left(day_view("OPEN", 264))


def test_purge_takes_the_clock_until_a_busy_event_is_five_minutes_away() -> None:
    purge = render(Panel(purge=23)).to_ascii()
    assert purge != render(Panel()).to_ascii()
    assert render(Panel(runway_min=95, purge=23)).to_ascii() == purge  # NEXT gives way
    for busy in (Panel(runway_min=5), Panel(call_left_min=20), Panel(countdown=("SWEEP", 9))):
        assert render(replace(busy, purge=23)).to_ascii() == render(busy).to_ascii()


# The alligator.

GATOR = Panel(waiting=[ASKED, DONE], runway_min=25, cleared=3, gator=(1, False))


def test_the_alligator_takes_the_queues_place_and_leaves_the_clock_and_floor() -> None:
    c = render(GATOR)
    assert c.px == render(replace(GATOR, waiting=[])).px  # no figure drawn under it
    assert {k for row in c.px[:14] for k in row[:44]} >= {"A", "Y", "a"}  # body, eye, jaw
    assert render(GATOR).px[:6] == render(Panel(runway_min=25, cleared=3)).px[:6]  # NEXT 25
    assert c.px[14:] == render(Panel(runway_min=25, cleared=3)).px[14:]  # the floor


def test_red_is_its_eye_alone_and_a_stack_shows_its_count() -> None:
    red = render(replace(GATOR, gator=(3, True)))
    assert "R" in keys(red) and "R" not in keys(render(GATOR))
    assert "C" in {k for row in red.px[:5] for k in row[:12]}  # x3, top left
    assert "C" not in {k for row in render(GATOR).px[:5] for k in row[:12]}


def test_in_a_call_only_its_eye_shows_and_the_queue_stays_hidden() -> None:
    c = render(replace(GATOR, runway_min=None, call_left_min=18))
    head = {k for row in c.px[:13] for k in row[:44]} - {"K"}
    assert head == {"A", "Y"}  # brow and eye above the water, nothing of the queue


def test_the_entrance_snaps_on_its_sound_and_ends_still() -> None:
    frames, holds, sound = gator_enters(GATOR)
    assert len(frames) == len(holds) and frames[-1].px == render(GATOR).px
    jaw_top = lambda c: min(y for y, row in enumerate(c.px) if "A" in row[30:40])  # noqa: E731
    assert jaw_top(frames[sound - 1]) < jaw_top(frames[sound])  # the sound is the jaw shutting
    frames, holds, sound = gator_returns(replace(GATOR, gator=(1, True)))
    assert sound is None and all("Y" not in row[:40] for f in frames[:-1] for row in f.px[6:13])
    assert any(f.px[0] != frames[-1].px[0] and f.px[1] == frames[-1].px[0] for f in frames)  # jolt
