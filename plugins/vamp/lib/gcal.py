"""Today's calls and busy blocks from Google Calendar, reduced to what the desk panel needs."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

HEAVY_HOURS = 4.0  # at or above this the day is call-heavy
OPEN_HOURS = 1.0  # at or below this the day is open


@dataclass
class Day:
    runway_min: int | None  # minutes until the next call or other busy event; None if none today
    call_left_min: int | None  # minutes left in the call in progress, if any
    meeting_hours: float
    first_call: str | None  # e.g. "9:30"

    @property
    def shape(self) -> str:
        if self.meeting_hours >= HEAVY_HOURS:
            return "HEAVY"
        return "OPEN" if self.meeting_hours <= OPEN_HOURS else "NORMAL"


def fetch_events(day: datetime | None = None, calendar_id: str = "primary") -> list[dict]:
    """Fetch one day's events from the Calendar API (network call, uses ADC)."""
    from lib.auth import get_calendar_service

    day = day or datetime.now().astimezone()
    start = day.replace(hour=0, minute=0, second=0, microsecond=0)
    result = (
        get_calendar_service()
        .events()
        .list(
            calendarId=calendar_id,
            timeMin=start.isoformat(),
            timeMax=(start + timedelta(days=1)).isoformat(),
            singleEvents=True,
            orderBy="startTime",
        )
        .execute()
    )
    return result.get("items", [])


def is_busy(event: dict) -> bool:
    """A timed event that takes him away, alone or not: not declined, free, all-day, or a
    focus-time, out-of-office or working-location block. A solo one (a pickup) ends the runway."""
    if "dateTime" not in event.get("start", {}) or event.get("status") == "cancelled":
        return False
    if event.get("eventType", "default") != "default" or event.get("transparency") == "transparent":
        return False
    attendees = event.get("attendees", [])
    return not any(a.get("self") and a.get("responseStatus") == "declined" for a in attendees)


def is_call(event: dict) -> bool:
    """A busy event with other people in it."""
    others = len(event.get("attendees", [])) > 1
    return is_busy(event) and (others or bool(event.get("hangoutLink")))


def _spans(events: list[dict], keep: Callable[[dict], bool]) -> list[tuple[datetime, datetime]]:
    return sorted(
        (
            datetime.fromisoformat(e["start"]["dateTime"]),
            datetime.fromisoformat(e["end"]["dateTime"]),
        )
        for e in events
        if keep(e)
    )


def summarize(events: list[dict], now: datetime, left: datetime | None = None) -> Day:
    """Reduce a day's events to runway, time left in the current call, and day shape.

    The runway runs to the next busy event of any kind; call time, the first call and the day
    shape count calls only. `left` is when he last left a call early: calls already under way
    then are over for him, so only a call starting after it is in progress."""
    calls = _spans(events, is_call)
    upcoming = [start for start, _ in _spans(events, is_busy) if start > now]
    current = [end for start, end in calls if start <= now < end and (not left or start > left)]
    return Day(
        runway_min=_minutes(upcoming[0] - now) if upcoming else None,
        call_left_min=_minutes(max(current) - now) if current else None,
        meeting_hours=sum((end - start).total_seconds() for start, end in calls) / 3600,
        first_call=clock(calls[0][0].astimezone(now.tzinfo)) if calls else None,
    )


def calls_ahead(events: list[dict], now: datetime) -> list[datetime]:
    """Start times of the calls still to come, in order and in `now`'s zone."""
    return [start.astimezone(now.tzinfo) for start, _ in _spans(events, is_call) if start > now]


def clock(t: datetime) -> str:
    """A twelve-hour time without am or pm, as the panel shows it: 9:30, 1:00."""
    return f"{t.hour % 12 or 12}:{t.minute:02d}"


def _minutes(delta: timedelta) -> int:
    return max(0, math.ceil(delta.total_seconds() / 60))
