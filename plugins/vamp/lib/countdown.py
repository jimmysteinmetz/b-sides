"""Sweep and focus countdowns, the macOS Focus that mutes banners during them, and the log.

One countdown runs at a time. It lives in a small file, so the `bar` commands, the queue's
keys and the daemon all see the same one; the daemon notices when it runs out. Every start,
end and queue jump is appended to a JSON-lines log that the timesheet draft can read.
"""

from __future__ import annotations

import json
import math
import subprocess
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

Kind = Literal["SWEEP", "FOCUS"]

STATE_FILE = Path.home() / ".busybar" / "countdown.json"
LOG_FILE = Path.home() / ".busybar" / "log.jsonl"
# Shortcuts the owner made once in the Shortcuts app; each holds a single Set Focus action
# that turns Do Not Disturb on (until turned off) or off.
FOCUS_ON = "Bar Focus On"
FOCUS_OFF = "Bar Focus Off"
DEFAULT_MIN: dict[Kind, int] = {"SWEEP": 20, "FOCUS": 60}


@dataclass(frozen=True)
class Countdown:
    kind: Kind
    start: datetime
    end: datetime

    def left_min(self, now: datetime) -> int:
        """Whole minutes left, rounded up, so the panel reads 1 until the very end."""
        return max(0, math.ceil((self.end - now).total_seconds() / 60))

    def over(self, now: datetime) -> bool:
        return now >= self.end


class Awake:
    """Holds off idle sleep until a countdown ends, so the Bar does not go dark mid-timer.

    `caffeinate -t` lets go by itself at the end, even if the daemon dies first. The screen
    may still turn off; only system sleep is held."""

    def __init__(self, spawn=subprocess.Popen) -> None:
        self._spawn = spawn
        self._proc = None
        self._end: datetime | None = None

    def until(self, end: datetime | None, now: datetime) -> None:
        """Stay awake until `end`; None lets the Mac sleep again."""
        if end == self._end:
            return
        if self._proc:
            self._proc.terminate()
            self._proc.wait()
            self._proc = None
        self._end = end
        if end and end > now:
            seconds = math.ceil((end - now).total_seconds())
            self._proc = self._spawn(["caffeinate", "-i", "-t", str(seconds)])


def current(path: Path = STATE_FILE) -> Countdown | None:
    """The countdown on file, run out or not; None when there is none or the file is bad."""
    try:
        raw = json.loads(path.read_text())
        return Countdown(
            raw["kind"], datetime.fromisoformat(raw["start"]), datetime.fromisoformat(raw["end"])
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


def focus_today(now: datetime, log_path: Path = LOG_FILE, path: Path = STATE_FILE) -> list[int]:
    """Minutes of each focus countdown started today, the running one so far included and
    empty ones left out."""
    blocks = []
    try:
        lines = log_path.read_text().splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            e = json.loads(line)
            if e["event"] == "end" and e["kind"] == "focus" and _today(e["started"], now):
                blocks.append(int(e["minutes"]))
        except (ValueError, KeyError, TypeError):
            continue
    running = current(path)
    if running and running.kind == "FOCUS":
        blocks.append(int((min(now, running.end) - running.start).total_seconds() // 60))
    return [m for m in blocks if m > 0]


def _today(stamp: str, now: datetime) -> bool:
    return datetime.fromisoformat(stamp).astimezone(now.tzinfo).date() == now.date()


def log(event: str, now: datetime, path: Path = LOG_FILE, **fields: object) -> None:
    path.parent.mkdir(exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps({"event": event, "at": now.isoformat(timespec="seconds"), **fields}))
        f.write("\n")


def run_shortcut(name: str) -> bool:
    """Run a macOS Shortcut by name. A failure never stops a countdown, so it only reports."""
    try:
        return subprocess.run(["shortcuts", "run", name], timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def start(
    kind: Kind,
    minutes: int,
    now: datetime,
    path: Path = STATE_FILE,
    log_path: Path = LOG_FILE,
    shortcut=run_shortcut,
) -> Countdown:
    """Start a countdown, ending any that is running, and turn Do Not Disturb on."""
    running = current(path)
    if running and not running.over(now):
        _close(running, "replaced", now, log_path)
    cd = Countdown(kind, now, now + timedelta(minutes=minutes))
    path.parent.mkdir(exist_ok=True)
    path.write_text(
        json.dumps({"kind": kind, "start": cd.start.isoformat(), "end": cd.end.isoformat()})
    )
    log("start", now, log_path, kind=kind.lower(), minutes=minutes)
    shortcut(FOCUS_ON)
    return cd


def finish(
    now: datetime,
    cancelled: bool = False,
    path: Path = STATE_FILE,
    log_path: Path = LOG_FILE,
    shortcut=run_shortcut,
) -> Countdown | None:
    """End the countdown on file, log it, and turn Do Not Disturb off. None if none ran."""
    cd = current(path)
    path.unlink(missing_ok=True)
    if cd is None:
        return None
    _close(cd, "cancelled" if cancelled else "done", now, log_path)
    shortcut(FOCUS_OFF)
    return cd


def _close(cd: Countdown, how: str, now: datetime, log_path: Path) -> None:
    # A countdown that ran out while the Mac slept ended on time, not when the daemon woke.
    ended = min(now, cd.end)
    log(
        "end",
        ended,
        log_path,
        kind=cd.kind.lower(),
        how=how,
        started=cd.start.isoformat(timespec="seconds"),
        minutes=round((ended - cd.start).total_seconds() / 60),
    )
