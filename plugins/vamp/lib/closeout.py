"""End-of-day close-out: a next step, or "finished", for every open Claude session.

The answers go to ~/.busybar/closeout/<date>.json. That file is also the daemon's signal to
keep the Bar dark for the rest of the day, and a copy goes to Cloud Storage for the morning
brief job.
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime
from pathlib import Path
from typing import Any

from lib.handoff import Card

FOLDER = Path.home() / ".busybar" / "closeout"
BUCKET = os.environ.get("BUSYBAR_CLOSEOUT_BUCKET", "")  # read by the morning brief job
DONE = "d"  # the answer that marks a session finished
PARK = "p"  # the answer that parks a session, optionally followed by Jimmy's #tags


def path_for(day: date, folder: Path = FOLDER) -> Path:
    return folder / f"{day.isoformat()}.json"


def closed(day: date, folder: Path = FOLDER) -> bool:
    """True once the day has been closed out."""
    return path_for(day, folder).exists()


def previous(folder: Path = FOLDER) -> tuple[datetime | None, dict[str, dict[str, Any]]]:
    """When the last close-out was saved, and its entries by session id."""
    files = sorted(folder.glob("*.json"))
    if not files:
        return None, {}
    try:
        data = json.loads(files[-1].read_text())
        entries = {e["session"]: e for e in data["sessions"]}
        return datetime.fromisoformat(data["closed_at"]), entries
    except (OSError, ValueError, KeyError, TypeError):
        return None, {}


def suggest(card: Card, before: dict[str, Any] | None, before_at: datetime | None) -> str:
    """What Enter keeps for a session: the last close-out's answer if the session has not
    moved since, otherwise what its latest handoff block says it needs."""
    if before and before_at and card.since <= before_at:
        return DONE if before.get("finished") else before.get("next") or ""
    return card.needs or ""


def park_tags(answer: str) -> list[str] | None:
    """The #tags of a park answer (`p`, or `p #verizon`), or None when it is not one. Only
    #tags may follow, so a next step that starts with "p " is still a next step."""
    words = answer.split()
    if words and words[0].lower() == PARK and all(w.startswith("#") for w in words[1:]):
        return words[1:]
    return None


def entry(card: Card, answer: str) -> dict[str, Any]:
    """One session's close-out. A parked session gets its park list name in `parked` once
    the park has succeeded; until then it has neither a next step nor `finished`."""
    finished = answer.strip().lower() == DONE
    parking = park_tags(answer) is not None
    return {
        "session": card.session_id,
        "title": card.title,
        "client": card.client,
        "goal": card.goal,
        "due": card.due.isoformat() if card.due else None,
        "finished": finished,
        "parked": None,
        "next": None if finished or parking else answer.strip() or None,
    }


def save(entries: list[dict[str, Any]], now: datetime, folder: Path = FOLDER) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = path_for(now.date(), folder)
    day = {"date": now.date().isoformat(), "closed_at": now.isoformat(), "sessions": entries}
    path.write_text(json.dumps(day, indent=2))
    return path


def upload(path: Path, bucket: str = BUCKET) -> str:
    """Copy a close-out to Cloud Storage with the gcloud application-default login."""
    if not bucket:
        raise RuntimeError("BUSYBAR_CLOSEOUT_BUCKET is not set")
    from google.auth import default
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    creds, _ = default(scopes=["https://www.googleapis.com/auth/devstorage.read_write"])
    name = f"closeout/{path.name}"
    media = MediaFileUpload(str(path), mimetype="application/json")
    storage = build("storage", "v1", credentials=creds)
    storage.objects().insert(bucket=bucket, name=name, media_body=media).execute()
    return f"gs://{bucket}/{name}"
