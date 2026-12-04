"""The facts the morning brief is written from, on invented events."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib.brief import calendar_facts
from tests.test_gcal import at, call

ME = {"email": "me@example.com", "self": True}


def test_calendar_facts_lists_busy_events_with_people_and_notes() -> None:
    people = [ME, {"email": "pat@example.com", "displayName": "Pat Doe"}, {"email": "lee@ex.com"}]
    room = {"email": "room@resource.example.com", "resource": True}
    events = [
        call(
            "9:30",
            "10:00",
            summary="Acme standup",
            attendees=[*people, room],
            description="<p>Agenda:<br>demo the  map</p>",
        ),
        call(
            "13:00",
            "13:30",
            summary="Client sync",
            description="Notes at https://x.example.com/d\n____________\n"
            "Microsoft Teams meeting Join: https://teams.example.com/j Passcode: abc",
        ),
        call("14:00", "14:30", summary="Weekly", description="Join Zoom Meeting https://z.ex/1"),
        call("15:00", "15:30", summary="Pickup", attendees=[]),
        call(
            "11:00",
            "12:00",
            summary="Declined",
            attendees=[{**ME, "responseStatus": "declined"}, {"email": "x@example.com"}],
        ),
        {"start": {"date": "2026-11-20"}, "end": {"date": "2026-11-21"}, "summary": "All day"},
    ]
    assert calendar_facts(events, at("7:00")).splitlines() == [
        "TODAY  Friday November 20: 1.5 hours of calls",
        "9:30am-10:00am  Acme standup  [call]  with Pat Doe, lee",
        "    notes: Agenda: demo the map",
        "1:00pm-1:30pm  Client sync  [call]  with them",
        "    notes: Notes at",
        "2:00pm-2:30pm  Weekly  [call]  with them",
        "3:00pm-3:30pm  Pickup  [solo block]",
    ]


def test_calendar_facts_says_when_the_day_is_empty() -> None:
    assert calendar_facts([], at("7:00")).endswith("No calls or busy blocks.")
