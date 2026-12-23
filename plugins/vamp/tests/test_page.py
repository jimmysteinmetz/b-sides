"""Tests for the vamp page's server. All names and data are invented."""

from __future__ import annotations

import http.client
import json
import threading
import time
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from lib import park, purgerun
from tools import bar, page

AT = "2026-01-05T10:00:00+00:00"
SCANNED = "2026-01-06T10:00:00+00:00"
WOKE = {"at": "2026-01-06T09:00:00+00:00", "trigger": "reply", "why": "Sam wrote back"}


def _item(name: str, **over: object) -> dict:
    item = {"id": name, "kind": "session", "title": "Toy work", "line": f"The {name} line"}
    item |= {"tier": "week", "session": f"s-{name}", "cwd": "/work/toy", "project": "toy"}
    item |= {"created": AT, "purges": 1, "open": ["Rename the column", "Tidy up"]}
    return item | {"brief": "Goal: toy\n\nOld session: claude --resume s"} | over


def _task(name: str, **over: object) -> dict:
    item = {k: v for k, v in _item(name).items() if k not in ("open", "brief")}
    return item | {"kind": "task"} | over


class Client:
    """The page's side of the server, over a real socket."""

    def __init__(self, base: Path) -> None:
        (base / "park").mkdir()
        self.base, self.folder = base, base / "park"
        self.server = page.Server(page.Desk(base), 0)
        self.host = f"127.0.0.1:{self.server.server_port}"
        self.headers = {"Origin": f"http://{self.host}", "Content-Type": "application/json"}

    def ask(self, method: str, path: str, body: object = None, **headers: str | None) -> tuple:
        sent = {"Host": self.host} | (self.headers if method == "POST" else {})
        sent |= {k.replace("_", "-"): v for k, v in headers.items()}
        link = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        raw = body if isinstance(body, str) else json.dumps(body)
        link.request(method, path, raw, {k: v for k, v in sent.items() if v is not None})
        answer = link.getresponse()
        text = answer.read().decode()
        link.close()
        return answer, json.loads(text) if path.startswith("/api") else text

    def act(self, item: dict, action: str, **more: object) -> tuple[int, dict]:
        body = {"id": item["id"], "created": item["created"], "action": action, **more}
        answer, out = self.ask("POST", "/api/act", body)
        return answer.status, out

    def save(self, *items: dict) -> None:
        for item in items:
            park.save(item, self.folder)

    def items(self) -> dict[str, dict]:
        return {i["id"]: i for i in park.load(self.folder)}

    def news(self, **items: dict) -> None:
        quiet = {"status": "quiet", "now": "no news", "do": "", "open": [], "same_as": ""}
        saved = {"at": SCANNED, "items": {name: quiet | of for name, of in items.items()}}
        (self.base / "news.json").write_text(json.dumps(saved))

    def rows(self) -> dict[str, dict]:
        return {r["id"]: r for r in self.ask("GET", "/api/list")[1]["rows"]}


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Client]:
    monkeypatch.setattr(page.Desk, "morning", lambda *_: None)  # else a test run at 8 scans
    monkeypatch.setattr(park, "expires_in", lambda *_: 20)  # nor look for real transcripts
    monkeypatch.setattr(page, "cmux_to_front", lambda: None)
    client = Client(tmp_path)
    threading.Thread(target=client.server.serve_forever, args=(0.01,), daemon=True).start()
    yield client
    client.server.shutdown()
    client.server.server_close()


def _until(true: object) -> None:
    for _ in range(300):
        if true():
            return
        time.sleep(0.01)
    raise AssertionError("it never happened")


def test_only_the_page_itself_can_change_things(desk: Client) -> None:
    item = _item("alpha")
    desk.save(item)
    drop = {"id": "alpha", "created": AT, "action": "dropped"}
    port = desk.server.server_port
    for headers in (
        {"Host": f"evil.example:{port}"},  # a site whose name was pointed at 127.0.0.1
        {"Host": f"evil.example:{port}", "Origin": f"http://evil.example:{port}"},
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
        {"Origin": f"http://localhost:{port}"},  # not the page this Host serves
        {"Origin": None},
        {"Content_Type": "text/plain"},  # what a form or a no-cors fetch can send
        {"Content_Type": "application/x-www-form-urlencoded"},
    ):
        assert desk.ask("POST", "/api/act", drop, **headers)[0].status == 403, headers
        assert desk.ask("POST", "/api/scan", {}, **headers)[0].status == 403, headers
    assert desk.ask("GET", "/api/list", Host="evil.example")[0].status == 403
    assert desk.ask("GET", "/api/act")[0].status == 404  # a GET changes nothing
    assert desk.ask("POST", "/api/act", "[1]")[0].status == 400
    assert desk.ask("POST", "/api/act", "{")[0].status == 400
    assert desk.ask("POST", "/api/act", {"pad": "x" * page.BODY_MAX})[0].status == 400
    assert desk.items() == {"alpha": item}
    own = {"Host": f"localhost:{port}", "Origin": f"http://localhost:{port}"}
    assert desk.ask("POST", "/api/act", drop, **own)[0].status == 200


def test_the_page_runs_only_its_own_script_and_never_builds_markup(desk: Client) -> None:
    assert desk.server.server_address[0] == "127.0.0.1"
    answer, text = desk.ask("GET", "/")
    policy = answer.headers["Content-Security-Policy"]
    nonce = policy.split("script-src 'nonce-")[1].split("'")[0]
    assert text.count(f'nonce="{nonce}"') == 2 and "__NONCE__" not in text
    assert nonce not in desk.ask("GET", "/")[1]  # a new one each time
    for rule in ("default-src 'none'", "connect-src 'self'", "frame-ancestors 'none'"):
        assert rule in policy
    assert "base-uri 'none'" in policy and "unsafe" not in policy
    assert "Access-Control-Allow-Origin" not in answer.headers
    assert not any(word in text for word in ("innerHTML", "outerHTML", "insertAdjacentHTML"))


def test_rows_come_woken_first_then_by_tier(desk: Client) -> None:
    desk.save(
        _item("alpha", tier="someday", title="Zoo", due="2020-01-01"),
        _item("beta", tier="soon", title="Bee", fact="The demo is Friday"),
        _item("gamma", tier="someday", title="Bee", woke=WOKE),
        _item("delta", tier="week", title=None),
    )
    listing = desk.ask("GET", "/api/list")[1]
    assert [r["id"] for r in listing["rows"]] == ["gamma", "beta", "delta", "alpha"]
    assert listing["rows"][2]["topic"] == "Tasks from a toy session"
    assert listing["rows"][3]["due"] == "overdue" and listing["rows"][3]["due_now"]
    assert listing["news_at"] is None and listing["rows"][0]["news"] is None


def test_a_row_moves_past_its_neighbour_and_stays_where_he_put_it(desk: Client) -> None:
    names = ("alpha", "beta", "gamma", "delta")
    items = {n: _item(n, title=n, due=f"2026-02-0{d}") for d, n in enumerate(names, 1)}
    desk.save(*items.values())
    assert list(desk.rows()) == list(names)
    assert [(r["up"], r["down"]) for r in desk.rows().values()] == [
        (False, True), (True, True), (True, True), (True, False)
    ]  # fmt: skip
    assert desk.act(items["delta"], "up")[0] == 200
    assert desk.act(items["alpha"], "down")[0] == 200
    assert list(desk.rows()) == ["beta", "alpha", "delta", "gamma"]
    assert desk.act(items["beta"], "up")[0] == 409  # already first
    assert desk.act(items["gamma"], "down")[0] == 409
    # Parked since: each goes after the row it would have followed, wherever he moved that.
    desk.save(_item("eps", due="2026-03-01"), _item("first", tier="soon"))
    moved = ["first", "beta", "alpha", "delta", "eps", "gamma"]
    assert list(desk.rows()) == moved
    desk.act(items["beta"], "down")
    desk.act(items["beta"], "up")

    before = desk.items()
    answer, out = desk.ask("POST", "/api/act", {"action": "places", "places": {}})
    assert answer.status == 200 and not any("place" in i for i in desk.items().values())
    assert list(desk.rows()) == ["first", *names, "eps"]
    assert desk.ask("POST", "/api/act", out["undo"])[0].status == 200
    assert desk.items() == before and list(desk.rows()) == moved


def test_the_default_order_is_tier_then_the_quickest_first(desk: Client) -> None:
    takes = {"long": 60, "quick": 5, "unknown": 0, "later": 2}
    desk.save(
        _item("unscanned", tier="soon", due="2026-01-01", title="A"),
        _item("unknown", tier="soon", title="B"),
        _item("long", tier="soon", title="C"),
        _item("later", tier="week", title="C"),  # its topic does not lift it over a soon row
        _item("quick", tier="soon", title="D", due="2026-05-01"),
    )
    desk.news(**{name: {"minutes": m} for name, m in takes.items()})
    assert list(desk.rows()) == ["quick", "long", "unscanned", "unknown", "later"]


def test_a_mark_lasts_the_day_and_leaves_his_order_alone(desk: Client) -> None:
    names = ("alpha", "beta", "gamma", "delta")
    items = {n: _item(n, title=n, due=f"2026-02-0{d}") for d, n in enumerate(names, 1)}
    items["gamma"]["woke"] = WOKE
    desk.save(*items.values())
    assert list(desk.rows()) == ["gamma", "alpha", "beta", "delta"]
    status, out = desk.act(items["alpha"], "snooze")
    assert (status, out["said"]) == (200, "Snoozed for today: The alpha line")
    assert desk.act(items["delta"], "highlight")[0] == 200
    rows = desk.rows()
    assert list(rows) == ["delta", "gamma", "beta", "alpha"]
    assert [r["mark"] for r in rows.values()] == ["highlight", None, None, "snooze"]
    assert not any(r["up"] or r["down"] for r in rows.values())  # each alone in its band
    assert desk.act(items["gamma"], "down")[0] == 409  # a wake stays above until he deals with it
    # A move made while rows are marked must not make today's places last.
    assert desk.act(items["beta"], "highlight")[0] == 200
    assert desk.act(items["delta"], "up")[0] == 200
    assert list(desk.rows()) == ["delta", "beta", "gamma", "alpha"]
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    for item in desk.items().values():
        if "today" in item:
            desk.save(item | {"today": item["today"] | {"on": yesterday}})
    assert list(desk.rows()) == ["gamma", "alpha", "delta", "beta"]
    assert not any(r["mark"] for r in desk.rows().values())

    desk.act(items["alpha"], "highlight")
    undo = desk.act(items["alpha"], "snooze")[1]["undo"]
    assert desk.ask("POST", "/api/act", undo)[0].status == 200
    assert desk.rows()["alpha"]["mark"] == "highlight"
    assert desk.act(items["alpha"], "unmark")[0] == 200
    assert "today" not in desk.items()["alpha"]


def test_rows_and_loose_ends_say_how_long_the_scan_thinks_they_take(desk: Client) -> None:
    desk.save(_item("alpha"), _item("beta"))
    ends = [{"text": "Tidy up", "do": "", "minutes": 5}]
    desk.news(alpha={"minutes": 30, "open": ends}, beta={})  # beta: a scan from before estimates
    rows = desk.rows()
    assert rows["alpha"]["minutes"] == 30
    assert [(o["do"], o["minutes"]) for o in rows["alpha"]["open"]] == [(None, None), (None, 5)]
    assert rows["beta"]["minutes"] is None


def test_news_shows_on_both_of_a_pair_and_not_on_what_was_parked_since(desk: Client) -> None:
    desk.save(
        _item("alpha"), _item("beta"), _item("gamma", created="2026-01-07T10:00:00+00:00", purges=2)
    )
    desk.news(
        alpha={"now": "Shipped 01-06", "status": "finished", "same_as": "beta"},
        beta={"same_as": "gone"},
        gamma={"now": "about an older item with this name", "same_as": "alpha"},
    )
    rows = desk.rows()
    assert rows["alpha"]["news"] == {"status": "finished", "now": "Shipped 01-06"}
    assert (rows["alpha"]["same"], rows["beta"]["same"]) == (["beta"], ["alpha"])
    assert rows["gamma"]["news"] is None and rows["gamma"]["same"] == []
    assert rows["gamma"]["flipped"] and not rows["alpha"]["flipped"]


def test_row_actions_change_the_list_and_undo_brings_the_item_back(desk: Client) -> None:
    item = _item("alpha", woke=WOKE)
    desk.save(item, _item("beta"))
    status, out = desk.act(item, "dropped")
    assert status == 200 and out["said"] == "Dropped, with 2 loose ends: The alpha line"
    (closed,) = (desk.folder / "done").glob("*.json")
    assert json.loads(closed.read_text())["outcome"] == "dropped"
    assert '"outcome": "dropped"' in (desk.base / "wakes.jsonl").read_text()
    assert desk.ask("POST", "/api/act", out["undo"])[0].status == 200
    assert desk.items()["alpha"] == item
    assert desk.ask("POST", "/api/act", out["undo"])[0].status == 409  # nothing left to undo

    undo = desk.act(item, "archive")[1]["undo"]
    (shelved,) = desk.ask("GET", "/api/list")[1]["archived"]
    assert shelved["id"] == undo["id"] and "alpha" not in desk.items()
    assert desk.ask("POST", "/api/act", undo)[0].status == 200
    assert desk.items()["alpha"] == item  # its name, purge count and wake too
    desk.act(item, "archive")
    (shelved,) = desk.ask("GET", "/api/list")[1]["archived"]
    assert desk.act(shelved, "unarchive")[0] == 200  # later, from the Archived section
    back = desk.items()[shelved["id"]]
    assert back["purges"] == 0 and not {"woke", "was", "archived"} & set(back)

    beta = desk.items()["beta"]
    assert desk.act(beta, "keep")[0] == 200 and desk.items()["beta"]["purges"] == 2
    assert desk.act(beta, "finish")[0] == 200
    assert park.last_purge(desk.base / "purge.json") is not None


def test_dismiss_clears_only_the_wake_he_saw(desk: Client) -> None:
    item = _item("alpha", woke=WOKE)
    desk.save(item)
    assert desk.act(item, "dismiss", seen="2026-01-06T08:00:00+00:00")[0] == 409
    assert desk.items()["alpha"]["woke"] == WOKE
    assert desk.act(item, "dismiss", seen=WOKE["at"])[0] == 200
    assert "woke" not in desk.items()["alpha"]


def test_a_stale_click_changes_nothing(desk: Client) -> None:
    item = _item("alpha")
    desk.save(item, _item("alphabet"))
    before = desk.items()
    old = item | {"created": "2026-01-01T10:00:00+00:00"}  # parked again since the page loaded
    for action in ("done", "dropped", "archive", "keep", "open", "do", "unarchive", "restore"):
        assert desk.act(old, action) == (409, {"error": page.STALE}), action
    assert desk.act(item | {"id": "alphab"}, "done")[0] == 409  # a prefix is not a name here
    assert desk.act(item, "done", text="Gone meanwhile") == (409, {"error": page.STALE})
    assert desk.act(item, "explode")[0] == 400 and desk.act(item, "ticket")[0] == 400
    assert desk.items() == before


def test_a_loose_end_closes_into_the_brief_and_reopens(desk: Client) -> None:
    item = _item("alpha")
    desk.save(item)
    status, out = desk.act(item, "dropped", text="Rename the column")
    saved = desk.items()["alpha"]
    assert status == 200 and saved["open"] == ["Tidy up"]
    assert "): Rename the column: not doing\nOld session:" in saved["brief"]
    assert desk.ask("POST", "/api/act", out["undo"])[0].status == 200
    assert desk.items()["alpha"] == item


def test_a_loose_end_splits_out_to_its_own_row_and_joins_again(desk: Client) -> None:
    item = _item("alpha", tier="soon", fact="The demo is Friday", client="acme")
    desk.save(item)
    status, out = desk.act(item, "split", text="Tidy up")
    task = desk.items()[out["undo"]["task"]["id"]]
    assert status == 200 and (task["kind"], task["line"]) == ("task", "Tidy up")
    assert (task["tier"], task["title"]) == ("week", "Toy work")  # soon needs a fact of its own
    assert (task["session"], task["tags"]) == (item["session"], ["acme", "toy"])
    assert desk.items()["alpha"]["open"] == ["Rename the column"]
    assert f"): Tidy up: moved to its own row, {task['id']}\n" in desk.items()["alpha"]["brief"]
    assert [r["topic"] for r in desk.rows().values()] == ["Toy work"] * 2
    assert desk.ask("POST", "/api/act", out["undo"])[0].status == 200
    assert desk.items() == {"alpha": item}
    assert desk.act(item, "split")[0] == 400  # a whole session has nothing to split out of


def test_a_session_says_when_its_transcript_is_about_to_go(
    desk: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk.save(_item("alpha"), _task("beta"))
    for days, shown in ((20, None), (7, 7), (0, 0), (None, "gone")):
        monkeypatch.setattr(park, "expires_in", lambda *_, days=days: days)
        rows = desk.rows()
        assert (rows["alpha"]["expires"], rows["beta"]["expires"]) == (shown, None)


def test_the_page_opens_only_when_it_answers_and_a_taken_port_is_one_log_line(
    desk: Client, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    port, launched = desk.server.server_port, []
    monkeypatch.setattr(page.click, "launch", launched.append)
    assert page.visit("#purge", port) == f"Opened http://127.0.0.1:{port}/#purge"
    assert launched == [f"http://127.0.0.1:{port}/#purge"]

    serve = page.serve
    monkeypatch.setattr(page, "serve", lambda: serve(port, desk.base))
    bar.serve_page()  # returns instead of raising, so the thread ends and the Bar draws on
    err = capsys.readouterr().err
    assert err.startswith("The vamp page is not running:") and err.count("\n") == 1

    spare = page.Server(page.Desk(desk.base), 0)
    spare.server_close()
    with pytest.raises(page.click.ClickException, match="kickstart"):
        page.visit("", spare.server_port)
    assert len(launched) == 1


def test_open_clears_the_wake_and_says_when_cmux_will_not(
    desk: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    item = _item("alpha", woke=WOKE, purges=2)
    desk.save(item)

    def down(*_: object, **__: object) -> str:
        raise page.CmuxError("cmux is not running")

    monkeypatch.setattr(page, "open_item", down)
    assert desk.act(item, "open") == (422, {"error": "cmux is not running"})
    assert desk.items()["alpha"] == item
    opened: list[bool] = []
    monkeypatch.setattr(page, "open_item", lambda _, behind: opened.append(behind) or "Opened.")
    assert desk.act(item, "open-behind") == (200, {"said": "Opened."}) and opened == [True]
    assert desk.items()["alpha"] == {k: v for k, v in item.items() if k != "woke"} | {"purges": 0}


def test_do_it_and_ticket_run_only_where_they_can_work(
    desk: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _item("alpha")
    task, other = _task("beta"), _task("gamma", project="tools")
    desk.save(session, task, other)
    ends = [{"text": "Tidy up", "do": "comment on TOY-7"}, {"text": "Not there", "do": "x"}]
    desk.news(alpha={"open": ends, "do": "not for a session"}, beta={"do": "move TOY-9 to Done"})
    rows = desk.rows()
    assert [o["do"] for o in rows["alpha"]["open"]] == [None, "comment on TOY-7"]
    assert (rows["alpha"]["do"], rows["beta"]["do"]) == (None, "move TOY-9 to Done")

    started, go = [], threading.Event()
    answer = {"done": True, "said": "TOY-12 created", "created": ["https://jira.example/TOY-12"]}

    def start(job: dict, context: str, project: str | None) -> tuple:
        started.append((job, context, project))
        return "proc", Path("log")

    def finish(*_: object) -> dict:
        assert go.wait(5)
        return answer

    monkeypatch.setattr(purgerun, "start", start)
    monkeypatch.setattr(purgerun, "finish", finish)
    refused = [
        desk.act(session, "do", text="Rename the column", seen="anything"),  # nothing offered
        desk.act(session, "do", text="Tidy up", seen="something else"),  # a newer scan's job
        desk.act(task, "ticket"),  # no board saved yet
        desk.act(other, "do", seen=None),
    ]
    assert [status for status, _ in refused] == [409] * 4 and not started
    assert desk.act(task, "board", link="hm, not sure")[0] == 400
    assert desk.act(task, "board", link="https://toy.example/projects/TOY/boards/3")[0] == 200
    assert desk.act(other, "board", link="none")[0] == 200
    listing = desk.ask("GET", "/api/list")[1]
    assert listing["boards"] == {"toy": "TOY", "tools": "none"}
    assert listing["sites"] == {"TOY": "https://toy.example"}
    assert desk.act(other, "ticket")[0] == 409

    assert desk.act(session, "do", text="Tidy up", seen="comment on TOY-7")[0] == 200
    assert desk.act(session, "ticket", text="Tidy up")[0] == 409  # one run on it at a time
    assert desk.act(task, "ticket")[0] == 200
    (job, context, project), (ticketed, _, board) = started
    assert (job["kind"], job["line"], job["detail"]) == ("task", "Tidy up", session["brief"])
    assert job["id"].startswith("alpha-") and project is None and board == "TOY"
    assert "Do exactly this and no more: comment on TOY-7" in context and ticketed["id"] == "beta"
    assert {r["state"] for r in desk.ask("GET", "/api/list")[1]["runs"]} == {"running"}
    go.set()
    _until(lambda: "beta" not in desk.items() and desk.items()["alpha"]["open"] != session["open"])
    assert "): Tidy up: TOY-12 created\n" in desk.items()["alpha"]["brief"]
    (closed,) = (desk.folder / "done").glob("*-beta.json")
    assert json.loads(closed.read_text())["outcome"] == "ticketed"
    _until(lambda: {r["state"] for r in desk.ask("GET", "/api/list")[1]["runs"]} == {"done"})
    assert desk.ask("GET", "/api/list")[1]["runs"][0]["links"] == answer["created"]


def test_a_run_that_fails_leaves_the_item_and_says_why(
    desk: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = _task("beta")
    desk.save(task)
    (desk.base / "project-boards.json").write_text('{"toy": "TOY"}')

    def missing(*_: object) -> None:
        raise FileNotFoundError(2, "No such file or directory", "claude")

    monkeypatch.setattr(purgerun, "start", missing)
    status, out = desk.act(task, "ticket")
    assert status == 422 and "claude" in out["error"]

    def broken(*_: object) -> None:
        raise KeyError("structured_output")

    monkeypatch.setattr(purgerun, "start", lambda *_: ("proc", Path("log")))
    monkeypatch.setattr(purgerun, "finish", broken)
    assert desk.act(task, "ticket")[0] == 200
    _until(lambda: desk.ask("GET", "/api/list")[1]["runs"][0]["state"] == "not done")
    assert desk.items()["beta"] == task


def test_one_scan_at_a_time_and_a_failed_one_says_so(
    desk: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk.save(_item("alpha"))
    go, asked = threading.Event(), []

    def scan(items: list, now: datetime, news_file: Path) -> tuple:
        asked.append((len(items), news_file))
        assert go.wait(5)
        return {}, "The scan failed (budget spent); going on without it."

    monkeypatch.setattr(purgerun, "scan", scan)
    assert desk.ask("POST", "/api/scan", {})[0].status == 200
    assert desk.ask("POST", "/api/scan", {})[0].status == 409
    assert desk.ask("GET", "/api/list")[1]["scan"]["running"]
    go.set()
    _until(lambda: not desk.ask("GET", "/api/list")[1]["scan"]["running"])
    assert "budget spent" in desk.ask("GET", "/api/list")[1]["scan"]["failed"]
    assert asked == [(1, desk.base / "news.json")]


def test_the_morning_scan_runs_once_on_a_weekday_morning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "park").mkdir()
    zone = ZoneInfo("America/Chicago")
    tuesday = datetime(2026, 1, 6, 7, 1, tzinfo=zone)
    ran: list[datetime] = []

    def runs(now: datetime, *, over: page.Desk | None = None) -> bool:
        desk = over or page.Desk(tmp_path)
        monkeypatch.setattr(desk, "scan", lambda: ran.append(now))
        before = len(ran)
        desk.morning(now)
        return len(ran) > before

    assert not runs(tuesday)  # an empty list has no news to look for
    park.save(_item("alpha"), tmp_path / "park")
    desk = page.Desk(tmp_path)
    assert runs(tuesday, over=desk) and not runs(tuesday.replace(minute=2), over=desk)
    assert runs(tuesday.replace(day=7), over=desk)  # and again the next day
    assert not runs(tuesday.replace(hour=6, minute=59)) and not runs(tuesday.replace(hour=12))
    assert not runs(tuesday.replace(day=10)) and not runs(tuesday.replace(day=11))  # a weekend
    news = tmp_path / "news.json"
    news.write_text(json.dumps({"at": "2026-01-06T12:30:00+00:00", "items": {}}))  # 6:30 there
    assert not runs(tuesday)
    news.write_text(json.dumps({"at": "2026-01-06T04:00:00+00:00", "items": {}}))  # 22:00 Monday
    assert runs(tuesday)
