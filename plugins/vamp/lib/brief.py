"""The morning brief (`vamp brief`): today's calendar plus what `vamp morning` lists,
written up by Gemini on Vertex AI as a page to read first thing. Text for now; the plan's
audio version would read the same script."""

from __future__ import annotations

import os
import re
from datetime import datetime

from lib import gcal

PROJECT = os.environ.get("BUSYBAR_GCP_PROJECT", "")  # the GCP project billed for Gemini
MODEL = "gemini-3.8-flash"
URL = (
    f"https://aiplatform.googleapis.com/v1/projects/{PROJECT}/locations/global"
    f"/publishers/google/models/{MODEL}:generateContent"
)
MAX_PEOPLE = 8
MAX_NOTES = 300  # characters of an event's description kept
# shortcut: cuts the Teams, Zoom and Meet invite text seen so far; add another app's when it shows
JOIN_TEXT = re.compile(r"_{10,}|-::~|Microsoft Teams meeting|Join Zoom|Join with Google Meet")
PROMPT = """\
You write Jimmy's morning brief, the page he reads first thing to frame his day. His day
mixes client calls with Claude Code sessions he supervises. Write about 400 words of plain
text for a terminal: no markdown, headings or bold.

1. The day's shape in a sentence or two: hours of calls, the first call, any hard stop.
2. The calls in order, one line each: start time, what it is, who (a few first names,
   and a count for large calls). When something open below concerns the same client,
   project or people, add what to have ready.
3. What is waiting on him, in short paragraphs: anything that woke (a reply came, or
   someone is blocked) first, then soon items, dated ones first, then sessions carried
   over from the last close-out with their next step.

Use only the facts given and leave out what they do not say. Name park items by their
name and sessions by their title, so he can find them. Do not rank or judge urgency
beyond what the facts state."""


def _time(t: datetime) -> str:
    return f"{t.hour % 12 or 12}:{t.minute:02d}{'am' if t.hour < 12 else 'pm'}"


def calendar_facts(events: list[dict], now: datetime) -> str:
    """Today's busy events as lines for the model: time, title, call or solo, who, notes."""
    day = gcal.summarize(events, now)
    lines = [f"TODAY  {now:%A %B} {now.day}: {day.meeting_hours:.1f} hours of calls"]
    for e in filter(gcal.is_busy, events):
        start, end = (
            datetime.fromisoformat(e[k]["dateTime"]).astimezone(now.tzinfo)
            for k in ("start", "end")
        )
        who = [
            (a.get("displayName") or a.get("email", "")).split("@")[0]
            for a in e.get("attendees", [])
            if not a.get("self") and not a.get("resource")
        ]
        line = f"{_time(start)}-{_time(end)}  {e.get('summary', '(no title)')}"
        line += "  [call]" if gcal.is_call(e) else "  [solo block]"
        if who:
            more = len(who) - MAX_PEOPLE
            line += "  with " + ", ".join(who[:MAX_PEOPLE]) + (f" and {more} more" * (more > 0))
        lines.append(line)
        # the agenda only: no join links, meeting ids or passcodes
        notes = JOIN_TEXT.split(re.sub(r"<[^>]+>", " ", e.get("description", "")))[0]
        if notes := " ".join(re.sub(r"https?://\S+", "", notes).split()):
            lines.append(f"    notes: {notes[:MAX_NOTES]}")
    if len(lines) == 1:
        lines.append("No calls or busy blocks.")
    return "\n".join(lines)


def write(facts: str) -> str:
    """Gemini's brief from the facts, signed in with the owner's application-default login."""
    if not PROJECT:
        raise RuntimeError("Set BUSYBAR_GCP_PROJECT to the GCP project that runs Gemini.")
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    body = {
        "systemInstruction": {"parts": [{"text": PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": facts}]}],
        "generationConfig": {"thinkingConfig": {"thinkingLevel": "low"}},  # 47 s at the default
    }
    # bill the call to PROJECT, not to whatever quota project ADC was last set to
    session = AuthorizedSession(creds.with_quota_project(PROJECT))
    resp = session.post(URL, json=body, timeout=120)
    resp.raise_for_status()
    parts = resp.json()["candidates"][0]["content"]["parts"]
    return "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
