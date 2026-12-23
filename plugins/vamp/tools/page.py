"""The vamp page: the park list and the purge in the browser, at http://127.0.0.1:8267/. The Bar
daemon serves it, on this Mac only.

The park files stay the only source of truth: every action reads its item again and changes only
that. The server itself holds just the runs and the scan in progress, so the page, the CLI and the
wake checks can all write at once.

The buttons start programs, and any website open in the browser can send requests to 127.0.0.1.
So a request must name this server as its `Host`, and a change must also be a JSON POST whose
`Origin` is the page itself.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import subprocess
import sys
import threading
from collections.abc import Callable
from contextlib import suppress
from datetime import date, datetime, timedelta
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import click

# Allow imports from repo root
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import park, purgerun
from lib.cmux import CmuxError
from tools.agent_queue import EXPIRY_WARN_DAYS, due_label
from tools.agent_queue import _run_context as run_context
from tools.park import open_item

PORT = 8267  # V-A-M-P on a phone keypad
HTML = Path(__file__).with_name("page.html")
BODY_MAX = 64 * 1024
MORNING = range(7, 12)  # the hours in which a weekday's own scan may start
RUN_SHOWN = timedelta(hours=12)  # how long a finished run's result stays on the page
STALE = "Changed since you loaded it."


class Refused(Exception):
    """An action the page asked for that cannot go ahead, and the HTTP status that says so."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def topic(item: dict[str, Any]) -> str:
    return item.get("title") or f"Tasks from a {item.get('project') or '?'} session"


def in_order(items: list[dict[str, Any]], found: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """By tier, then the quickest to finish first by the scan's `found` (his ask, 2026-12-23),
    those with no estimate last, until he moves a row: from then on each stays in the `place` he
    gave it. A row with no place yet, parked since he last moved one, comes right after the row
    it would have followed."""

    def rank(item: dict[str, Any]) -> tuple:
        takes = found[item["id"]].get("minutes") or float("inf")
        return park.TIERS.index(item["tier"]), takes, item.get("due") or "~", item["created"]

    usual = sorted(items, key=rank)
    order = sorted((i for i in usual if "place" in i), key=lambda i: i["place"])
    for n, item in enumerate(usual):
        if "place" not in item:
            order.insert(order.index(usual[n - 1]) + 1 if n else 0, item)
    return order


def marked(item: dict[str, Any], today: date) -> str | None:
    """`highlight` or `snooze` when he marked the row today; a mark ends with its day."""
    mark = item.get("today") or {}
    return mark.get("as") if mark.get("on") == today.isoformat() else None


def bands(items: list[dict[str, Any]], today: date) -> dict[str, tuple[int, int]]:
    """What comes before his own order: highlighted rows, then each woken one as the Bar ranks
    them, then the rest, then snoozed rows. A row moves up and down only inside its band."""
    woken = {item["id"]: (1, n) for n, item in enumerate(park.woken(items))}
    by_mark = {"highlight": (0, 0), "snooze": (3, 0)}
    return {i["id"]: by_mark.get(marked(i, today)) or woken.get(i["id"], (2, 0)) for i in items}


def offers(item: dict[str, Any], found: dict[str, Any]) -> dict[str | None, str]:
    """What the scan says a background run could do: by loose end, or under None for a task."""
    if item["kind"] == "task":
        return {None: found["do"]} if found.get("do") else {}
    ends = item.get("open") or []
    return {o["text"]: o["do"] for o in found.get("open") or [] if o["do"] and o["text"] in ends}


class Desk:
    """What the page shows and changes, all of it in `base` (~/.busybar)."""

    def __init__(self, base: Path) -> None:
        self.folder = base / park.FOLDER.name
        self.boards = base / park.BOARDS_FILE.name
        self.sites = base / park.SITES_FILE.name
        self.purged = base / park.PURGE_FILE.name
        self.wakes = base / park.WAKE_LOG.name
        self.news_file = base / purgerun.NEWS_FILE.name
        self.lock = threading.Lock()  # one change at a time, from reading an item to saving it
        self.runs: dict[tuple, dict[str, Any]] = {}
        self.scanning: dict[str, Any] = {"running": False, "failed": None}
        self.tried: date | None = None  # the day whose morning scan has been started

    def _news(self) -> dict[str, Any]:
        try:
            news = json.loads(self.news_file.read_text())
            return {"at": news["at"], "items": news["items"]}
        except (OSError, ValueError, KeyError, TypeError):
            return {"at": None, "items": {}}

    def _found(self, item: dict[str, Any], news: dict[str, Any]) -> dict[str, Any]:
        """The scan's news on an item, or none when it was parked after the scan."""
        at = news["at"] and datetime.fromisoformat(news["at"])
        if not at or datetime.fromisoformat(item["created"]) > at:
            return {}
        return news["items"].get(item["id"]) or {}

    def _saved(self, path: Path) -> dict[str, str]:
        try:
            return json.loads(path.read_text())
        except (OSError, ValueError):
            return {}

    def listing(self) -> dict[str, Any]:
        now = datetime.now().astimezone()
        items, news = park.load(self.folder), self._news()
        found = {i["id"]: self._found(i, news) for i in items}
        same = {(name, f["same_as"]) for name, f in found.items() if f.get("same_as")}
        same = {(a, b) for a, b in same | {(b, a) for a, b in same} if a != b and found.get(b)}
        rows, band = [], bands(items, now.date())
        shown = sorted(in_order(items, found), key=lambda i: band[i["id"]])
        spots = [None, *(band[i["id"]] for i in shown), None]
        for n, item in enumerate(shown, 1):
            of, do = found[item["id"]], offers(item, found[item["id"]])
            takes = {o["text"]: o.get("minutes") for o in of.get("open") or []}
            due = item.get("due") and date.fromisoformat(item["due"])
            expires = None  # days until Claude Code deletes a session's transcript, once few
            if item["kind"] == "session":
                days = park.expires_in(item["session"], now)
                expires = "gone" if days is None else days if days <= EXPIRY_WARN_DAYS else None
            rows.append(
                {k: item.get(k) for k in ("id", "created", "kind", "line", "tier", "fact")}
                | {k: item.get(k) for k in ("wake", "woke", "detail", "brief", "project", "place")}
                | {
                    "topic": topic(item),
                    "due": due and due_label(due, now.date()),
                    "due_now": bool(due) and due <= now.date(),
                    "threads": item.get("threads") or [],
                    "open": [
                        {"text": t, "do": do.get(t), "minutes": takes.get(t)}
                        for t in item.get("open") or []
                    ],
                    "minutes": of.get("minutes"),
                    "mark": marked(item, now.date()),
                    "up": spots[n - 1] == spots[n],
                    "down": spots[n + 1] == spots[n],
                    "do": do.get(None),
                    "news": {"status": of.get("status"), "now": of["now"]} if of else None,
                    "same": sorted(b for a, b in same if a == item["id"]),
                    "purges": item.get("purges", 0),
                    "flipped": item.get("purges", 0) >= park.FLIP_AFTER,
                    "expires": expires,
                }
            )
        shelved = park.load(self.folder / park.ARCHIVE)
        last = park.last_purge(self.purged)
        return {
            "rows": rows,
            "archived": [
                {k: i.get(k) for k in ("id", "created", "line", "archived")} | {"topic": topic(i)}
                for i in sorted(shelved, key=lambda i: i.get("archived") or "", reverse=True)
            ],
            "boards": self._saved(self.boards),
            "sites": self._saved(self.sites),
            "news_at": news["at"],
            "scan": self.scanning,
            "runs": [
                r
                for r in list(self.runs.values())
                if r["state"] == "running" or now - datetime.fromisoformat(r["at"]) < RUN_SHOWN
            ],
            "purge": {
                "last": last and last.isoformat(),
                "wakes": park.wake_tally(last, self.wakes),
            },
        }

    def _fresh(self, asked: dict[str, Any], folder: Path | None = None) -> dict[str, Any]:
        """The very item the page showed, read again; a park since then makes it another one."""
        for item in park.load(folder or self.folder):
            if (item["id"], item["created"]) == (asked.get("id"), asked.get("created")):
                return item
        raise Refused(409, STALE)

    def act(self, asked: dict[str, Any]) -> dict[str, Any]:
        """Do what a button says. Answers what to tell him, and the action that undoes it."""
        now, action, text = datetime.now().astimezone(), asked.get("action"), asked.get("text")
        if action == "finish":
            park.mark_purged(now, self.purged)
            return {"said": "Purge finished."}
        if action in ("open", "open-behind"):
            return self._open(asked, action == "open-behind", now)
        with self.lock:
            if action == "restore":
                back = park.restore(str(asked.get("id")), str(asked.get("created")), self.folder)
                if back is None:
                    raise Refused(409, STALE)
                return {"said": f"Back on the list: {back['line']}"}
            if action == "unarchive":
                shelved = self._fresh(asked, self.folder / park.ARCHIVE)
                back = park.unarchive(shelved, self.folder, undo=asked.get("undo") is True)
                return {"said": f"Back on the list: {back['line']}"}
            if action == "places":
                places = asked.get("places") or {}
                undo = {"action": "places", "places": self._place(places)}
                return {
                    "said": f"Back in {'your' if places else 'the default'} order.",
                    "undo": undo,
                }
            item = self._fresh(asked)
            this = {"id": item["id"], "created": item["created"]}
            ends = item.get("open") or []
            if action in ("reopen", "rejoin"):
                split = self._fresh(asked["task"]) if action == "rejoin" else None
                park.reopen_end(item, str(text), int(asked.get("at") or 0), self.folder)
                if split:
                    (self.folder / f"{split['id']}.json").unlink(missing_ok=True)
                return {"said": f"Back on the list: {text}"}
            if text is not None and text not in ends:
                raise Refused(409, STALE)
            match action:
                case "done" | "dropped" if text is not None:
                    undo = this | {"action": "reopen", "text": text, "at": ends.index(text)}
                    how = "done" if action == "done" else "not doing"
                    park.close_end(item, text, how, now, self.folder)
                    return {"said": f"{action.capitalize()}: {text}", "undo": undo}
                case "split" if text is not None:
                    undo = this | {"action": "rejoin", "text": text, "at": ends.index(text)}
                    task = park.split_end(item, text, now, self.folder)
                    undo["task"] = {"id": task["id"], "created": task["created"]}
                    return {"said": f"On its own row now, as {task['id']}: {text}", "undo": undo}
                case "done" | "dropped":
                    park.done(item, now, self.folder, action, self.wakes)
                    count = f"{len(ends)} loose end{'s' * (len(ends) != 1)}"
                    said = f"{action.capitalize()}{f', with {count}' * bool(ends)}: {item['line']}"
                    return {"said": said, "undo": this | {"action": "restore"}}
                case "archive":
                    word = park.archive(item, now, self.folder, self.wakes)
                    undo = this | {"action": "unarchive", "id": word, "undo": True}
                    return {"said": f"Archived: {item['line']}", "undo": undo}
                case "dismiss":  # `seen` is the wake he saw; a newer one stays
                    if (item.get("woke") or {}).get("at") != asked.get("seen"):
                        raise Refused(409, STALE)
                    park.clear_wake(item, "dismissed", now, self.folder, self.wakes)
                case "up" | "down":
                    self._move(item, action == "down", now.date())
                case "highlight" | "snooze" | "unmark":
                    undo = this | {"action": marked(item, now.date()) or "unmark"}
                    item.pop("today", None)
                    if action != "unmark":
                        item["today"] = {"on": now.date().isoformat(), "as": action}
                    park.save(item, self.folder)
                    said = {"highlight": "Highlighted for today", "snooze": "Snoozed for today"}
                    said = said.get(action, "No longer marked for today")
                    return {"said": f"{said}: {item['line']}", "undo": undo}
                case "keep":
                    item["purges"] = item.get("purges", 0) + 1
                    park.save(item, self.folder)
                case "board" if item.get("project"):
                    link = str(asked.get("link") or "")
                    if park.set_board(item["project"], link, self.boards, self.sites) is None:
                        raise Refused(400, "No Jira project in that. Give a board link or a key.")
                case "do" | "ticket" if text is not None or item["kind"] == "task":
                    self._start(item, text, action, asked.get("seen"), now)
                case _:
                    raise Refused(400, f"No such action here: {action}")
        return {"said": ""}

    def _place(self, places: dict[str, int]) -> dict[str, int]:
        """Put the rows in these places, by name, and no others: none is the default order.
        Returns the places they had, to undo it."""
        items = park.load(self.folder)
        for item in items:
            if item.get("place") != places.get(item["id"]):
                kept = {k: v for k, v in item.items() if k != "place"}
                new = {"place": places[item["id"]]} if item["id"] in places else {}
                park.save(kept | new, self.folder)
        return {i["id"]: i["place"] for i in items if "place" in i}

    def _move(self, item: dict[str, Any], down: bool, today: date) -> None:
        """Move a row past the one next to it on the page. Today's marks and wakes put rows out
        of his order, so it is his order that changes, and it is still there tomorrow."""
        items, news = park.load(self.folder), self._news()
        order = in_order(items, {i["id"]: self._found(i, news) for i in items})
        band = bands(items, today)
        ids = [i["id"] for i in order]
        shown = sorted(ids, key=band.__getitem__)
        to = shown.index(item["id"]) + (1 if down else -1)
        if not 0 <= to < len(shown) or band[shown[to]] != band[item["id"]]:
            raise Refused(409, STALE)
        row = order.pop(ids.index(item["id"]))
        ids.remove(item["id"])
        order.insert(ids.index(shown[to]) + down, row)
        self._place({each["id"]: place for place, each in enumerate(order)})

    def _open(self, asked: dict[str, Any], behind: bool, now: datetime) -> dict[str, Any]:
        said = open_item(self._fresh(asked), behind=behind)  # slow, so outside the lock
        if not behind:
            cmux_to_front()
        with self.lock:
            item = self._fresh(asked)
            if item.get("woke"):
                park.clear_wake(item, "opened", now, self.folder, self.wakes)
            item["purges"] = 0
            park.save(item, self.folder)
        return {"said": said}

    def _start(
        self, item: dict[str, Any], text: str | None, action: str, seen: Any, now: datetime
    ) -> None:
        """Start a background run on a task or a loose end. `seen` is what the button said it
        would do, so a scan that finished since cannot swap the job under his click."""
        key = (item["id"], item["created"], text)
        if self.runs.get(key, {}).get("state") == "running":
            raise Refused(409, "A background run is already going on this one.")
        found = self._found(item, self._news())
        head = park.parked_session(item["session"], park.load(self.folder), self.folder)
        context, project = run_context(item.get("title"), head, found), None
        if action == "do":
            what = offers(item, found).get(text)
            if not what or what != seen:
                raise Refused(409, STALE)
            context += f"\nDo exactly this and no more: {what}"
        else:
            project = self._saved(self.boards).get(item.get("project") or "")
            if not project or project == "none":
                raise Refused(409, "This project has no Jira board saved.")
            what = f"ticket in {project}"
        job = item
        if text is not None:  # the id names the run's log file, so each loose end needs its own
            name = f"{item['id']}-{hashlib.sha1(text.encode()).hexdigest()[:8]}"
            job = item | {"kind": "task", "line": text, "detail": item.get("brief"), "id": name}
        proc, log = purgerun.start(job, context, project)
        self.runs[key] = run = {
            "id": item["id"],
            "created": item["created"],
            "text": text,
            "line": text or item["line"],
            "what": what,
            "state": "running",
            "at": now.isoformat(timespec="seconds"),
        }
        outcome = "ticketed" if project else "done"
        threading.Thread(target=self._finish, args=(run, outcome, proc, log), daemon=True).start()

    def _finish(self, run: dict[str, Any], outcome: str, proc: Any, log: Path) -> None:
        """Wait for a run, then close what it did, unless he dealt with it meanwhile."""
        try:
            got = purgerun.finish(proc, log, datetime.fromisoformat(run["at"]))
        except Exception as exc:  # whatever went wrong, the row must stop saying "running"
            got = {"done": False, "said": f"the run failed: {exc}", "created": []}
        now, text = datetime.now().astimezone(), run["text"]
        with self.lock:
            try:
                item = self._fresh(run) if got["done"] else None
            except Refused:
                item = None
            if item and text is None:
                park.done(item, now, self.folder, outcome, self.wakes)
            elif item and text in (item.get("open") or []):
                park.close_end(item, text, got["said"] or outcome, now, self.folder)
            run |= {
                "state": "done" if got["done"] else "not done",
                "said": got["said"] or "no answer",
                "links": got["created"],
                "at": now.isoformat(timespec="seconds"),
            }

    def scan(self) -> dict[str, Any]:
        """Start the news scan, one at a time. Its news reaches the page through news.json."""
        with self.lock:
            if self.scanning["running"]:
                raise Refused(409, "A scan is already running.")
            self.scanning = {"running": True, "failed": None}
        threading.Thread(target=self._scan, daemon=True).start()
        return {"said": ""}

    def _scan(self) -> None:
        try:
            items = park.load(self.folder)
            news, said = purgerun.scan(items, datetime.now().astimezone(), self.news_file)
        except Exception as exc:  # whatever went wrong, the page must stop saying "scanning"
            news, said = {}, f"The scan failed ({exc})."
        self.scanning = {"running": False, "failed": None if news else said}

    def morning(self, now: datetime) -> None:
        """Start the day's own scan: on a weekday morning, once, when the list has something on
        it and the news is not already from today (his ask, 2026-12-22).
        shortcut: the try is remembered in memory, so a daemon restart that morning after a
        failed scan tries once more; save the date if that starts to cost."""
        if now.weekday() > 4 or now.hour not in MORNING or self.tried == now.date():
            return
        at = self._news()["at"]
        if at and datetime.fromisoformat(at).astimezone(now.tzinfo).date() == now.date():
            return
        if not park.load(self.folder):
            return
        self.tried = now.date()
        with suppress(Refused):  # one he started is already going, and does as well
            self.scan()


def cmux_to_front() -> None:
    """The click was in the browser, and cmux switching workspace may leave it behind that. The
    full path, since cmux puts an `open` of its own on PATH."""
    subprocess.run(["/usr/bin/open", "-a", "cmux"], check=False, timeout=10)


class Handler(BaseHTTPRequestHandler):
    server: Server

    def log_message(self, *_: object) -> None:
        """Nothing: the page asks every five seconds, and the log is for the Bar's trouble."""

    def _origin(self) -> str | None:
        """This server's own origin, or None when the request names another host: a website
        whose name was pointed at 127.0.0.1 still sends its own."""
        host, port = self.headers.get("Host"), self.server.server_port
        return f"http://{host}" if host in (f"127.0.0.1:{port}", f"localhost:{port}") else None

    def _send(self, status: int, kind: str, body: str, policy: str = "default-src 'none'") -> None:
        raw = body.encode()
        self.send_response(status)
        for name, value in (
            ("Content-Type", f"{kind}; charset=utf-8"),
            ("Content-Length", str(len(raw))),
            ("Content-Security-Policy", policy),
            ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "no-referrer"),
            ("Cache-Control", "no-store"),
        ):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(raw)

    def _answer(self, work: Callable[[], dict[str, Any]]) -> None:
        try:
            status, out = 200, work()
        except Refused as exc:
            status, out = exc.status, {"error": str(exc)}
        except (click.ClickException, CmuxError, park.ParkError, OSError) as exc:
            status, out = 422, {"error": str(exc)}
        except Exception as exc:
            status, out = 500, {"error": f"{type(exc).__name__}: {exc}"}
        self._send(status, "application/json", json.dumps(out))

    def _refuse(self, status: int, message: str) -> None:
        self._send(status, "application/json", json.dumps({"error": message}))

    def do_GET(self) -> None:
        if not self._origin():
            self._refuse(403, "Not this server.")
        elif self.path == "/":
            nonce = secrets.token_urlsafe(16)
            policy = (
                f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
                "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
            )
            self._send(200, "text/html", HTML.read_text().replace("__NONCE__", nonce), policy)
        elif self.path == "/api/list":
            self._answer(self.server.desk.listing)
        else:
            self._refuse(404, "Nothing here.")

    def do_POST(self) -> None:
        length = self.headers.get("Content-Length") or ""
        # Read before refusing: closing on an unread body can cut the answer off.
        raw = self.rfile.read(min(int(length), BODY_MAX + 1)) if length.isdigit() else b""
        origin, kind = self._origin(), self.headers.get_content_type()
        if not origin or self.headers.get("Origin") != origin or kind != "application/json":
            self._refuse(403, "Only the page itself can change things.")
            return
        try:
            asked = json.loads(raw) if len(raw) <= BODY_MAX else None
        except ValueError:
            asked = None
        if not isinstance(asked, dict):
            self._refuse(400, "That is not a request this server knows.")
        elif self.path == "/api/act":
            self._answer(lambda: self.server.desk.act(asked))
        elif self.path == "/api/scan":
            self._answer(self.server.desk.scan)
        else:
            self._refuse(404, "Nothing here.")


class Server(ThreadingHTTPServer):
    def __init__(self, desk: Desk, port: int = PORT) -> None:
        super().__init__(("127.0.0.1", port), Handler)
        self.desk = desk

    def service_actions(self) -> None:
        """Called by serve_forever between requests, and at least once per poll interval."""
        self.desk.morning(datetime.now().astimezone())


def visit(where: str = "", port: int = PORT) -> str:
    """Open the page in the browser, or say how to start it when it does not answer."""
    link = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        link.request("GET", "/api/list")
        up = link.getresponse().status == 200
    except (OSError, HTTPException):
        up = False
    finally:
        link.close()
    if not up:
        raise click.ClickException(
            "The vamp page is not answering. Start the daemon that serves it:\n"
            "  launchctl kickstart -k gui/$(id -u)/com.jstooling.busybar\n"
            "If that does not help, ~/.busybar/daemon.log says why."
        )
    address = f"http://127.0.0.1:{port}/{where}"
    click.launch(address)
    return f"Opened {address}"


def serve(port: int = PORT, base: Path = park.FOLDER.parent) -> None:
    """Serve the page until the process ends, waking each minute for the morning scan."""
    Server(Desk(base), port).serve_forever(poll_interval=60)
