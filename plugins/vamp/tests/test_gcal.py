"""Calendar reduction, on invented events."""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib.gcal import calls_ahead, clock, is_call, summarize

TZ = ZoneInfo("America/Chicago")
OTHERS = [{"email": "me@example.com", "self": True}, {"email": "them@example.com"}]


def at(hhmm: str) -> datetime:
    hour, minute = map(int, hhmm.split(":"))
    return datetime(2026, 11, 20, hour, minute, tzinfo=TZ)


def call(start: str, end: str, **extra: object) -> dict:
    return {
        "start": {"dateTime": at(start).isoformat()},
        "end": {"dateTime": at(end).isoformat()},
        "attendees": OTHERS,
        **extra,
    }


def test_what_counts_as_a_call() -> None:
    assert is_call(call("9:30", "10:00"))
    assert is_call(call("9:30", "10:00", attendees=[], hangoutLink="https://example.com/x"))
    assert not is_call({"start": {"date": "2026-11-20"}, "end": {"date": "2026-11-21"}})
    assert not is_call(call("9:30", "10:00", attendees=[]))  # a hold with nobody else in it
    assert not is_call(call("9:30", "10:00", eventType="focusTime"))
    assert not is_call(call("9:30", "10:00", transparency="transparent"))
    assert not is_call(call("9:30", "10:00", status="cancelled"))
    declined = [{"self": True, "responseStatus": "declined"}, {"email": "them@example.com"}]
    assert not is_call(call("9:30", "10:00", attendees=declined))


def test_runway_counts_up_to_the_next_call_and_rounds_up() -> None:
    events = [call("9:30", "10:00"), call("13:00", "14:00")]
    day = summarize(events, at("8:43"))
    assert (day.runway_min, day.call_left_min, day.first_call) == (47, None, "9:30")
    late = summarize(events, at("9:29").replace(second=30))
    assert late.runway_min == 1


def test_in_a_call_reports_time_left_and_the_call_after() -> None:
    day = summarize([call("9:30", "10:00"), call("13:00", "14:00")], at("9:42"))
    assert (day.call_left_min, day.runway_min) == (18, 198)


def test_leaving_a_call_early_ends_it_but_not_the_next_one() -> None:
    events = [call("9:30", "10:00"), call("10:00", "10:30"), call("13:00", "14:00")]
    left = summarize(events, at("9:45"), left=at("9:44"))
    assert (left.call_left_min, left.runway_min) == (None, 15)
    assert summarize(events, at("10:05"), left=at("9:44")).call_left_min == 25
    assert summarize(events, at("9:44"), left=at("9:44")).call_left_min is None  # the press


def test_overlapping_calls_run_until_the_last_one_ends() -> None:
    day = summarize([call("9:00", "10:00"), call("9:30", "10:30")], at("9:45"))
    assert day.call_left_min == 45


def test_no_more_calls_means_no_runway() -> None:
    day = summarize([call("9:30", "10:00")], at("15:00"))
    assert (day.runway_min, day.call_left_min) == (None, None)


def test_a_solo_busy_event_ends_the_runway_but_is_not_a_call() -> None:
    pickup = call("18:00", "18:15", attendees=[])
    day = summarize([call("15:00", "15:50"), pickup], at("16:10"))
    assert (day.runway_min, day.call_left_min) == (110, None)
    assert day.meeting_hours == 50 / 60 and day.first_call == "3:00"
    assert summarize([pickup], at("18:05")).call_left_min is None  # away, but not on a call


def test_markers_and_declined_events_never_end_the_runway() -> None:
    declined = [{"self": True, "responseStatus": "declined"}, {"email": "them@example.com"}]
    ignored = [
        call("16:30", "17:30", attendees=[], eventType="focusTime"),
        call("16:30", "17:00", attendees=[], eventType="outOfOffice"),
        call("16:30", "17:00", attendees=[], eventType="workingLocation"),
        call("16:30", "17:00", attendees=[], transparency="transparent"),
        call("16:30", "17:00", attendees=declined),
        call("16:30", "17:00", attendees=[], status="cancelled"),
        {"start": {"date": "2026-11-20"}, "end": {"date": "2026-11-21"}},
    ]
    assert summarize(ignored, at("16:10")).runway_min is None


def test_day_shape_follows_meeting_hours() -> None:
    assert summarize([], at("8:00")).shape == "OPEN"
    assert summarize([call("9:00", "11:00")], at("8:00")).shape == "NORMAL"
    heavy = [call("9:00", "11:00"), call("13:00", "15:00")]
    assert summarize(heavy, at("8:00")).shape == "HEAVY"


def test_first_call_uses_a_twelve_hour_clock() -> None:
    assert summarize([call("13:05", "14:00")], at("8:00")).first_call == "1:05"
    assert summarize([], at("8:00")).first_call is None


def test_calls_ahead_are_the_calls_not_yet_started_in_order() -> None:
    events = [
        call("14:00", "14:30"),
        call("9:00", "9:30"),
        call("10:00", "11:00"),  # in progress
        call("12:00", "12:15", attendees=[]),  # solo, not a call
        call("11:30", "12:00"),
    ]
    assert [clock(t) for t in calls_ahead(events, at("10:15"))] == ["11:30", "2:00"]
