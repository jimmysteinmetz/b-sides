"""Tests for pushing frames to the Bar and for the daemon's calendar cache."""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib.busybar import device
from lib.busybar.device import Device, DeviceError
from lib.busybar.scenes import Panel, render
from tools.bar import every


class FakeBar:
    """Records calls; `fail_uploads` makes that many uploads fail first."""

    def __init__(self, fail_uploads: int = 0) -> None:
        self.calls: list[str] = []
        self.fail_uploads = fail_uploads
        self.drawn: dict | None = None

    def assets_upload(self, app: str, filename: str, data: bytes) -> None:
        self.calls.append("upload")
        if self.fail_uploads:
            self.fail_uploads -= 1
            raise RuntimeError("Failed to open file for writing")
        self.uploaded = (app, filename, data)

    def display_draw(self, payload: dict) -> None:
        self.calls.append("draw")
        self.drawn = payload

    def display_clear(self, **kwargs: str) -> None:
        self.calls.append("clear")
        self.cleared = kwargs


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(device.time, "sleep", lambda _s: None)


def test_show_uploads_the_frame_and_draws_it_with_a_timeout() -> None:
    bar, frame = FakeBar(), render(Panel(runway_min=47))
    assert Device(bar).show(frame) is True
    assert bar.calls == ["upload", "draw"]
    assert bar.uploaded == (device.APP, device.FILE, frame.to_png())
    element = bar.drawn["elements"][0]
    assert bar.drawn["application_name"] == device.APP
    assert (element["type"], element["path"], element["x"], element["y"]) == (
        "image",
        device.FILE,
        0,
        0,
    )
    assert element["timeout"] == device.KEEP_S > device.REFRESH_S


def test_an_unchanged_frame_is_not_sent_again() -> None:
    bar = FakeBar()
    d = Device(bar)
    d.show(render(Panel(runway_min=47)))
    assert d.show(render(Panel(runway_min=47))) is False
    assert d.show(render(Panel(runway_min=46))) is True
    assert bar.calls == ["upload", "draw", "upload", "draw"]


def test_an_unchanged_frame_is_refreshed_before_its_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [1000.0]
    monkeypatch.setattr(device.time, "monotonic", lambda: clock[0])
    bar = FakeBar()
    d = Device(bar)
    d.show(render(Panel()))
    clock[0] += device.REFRESH_S - 1
    assert d.show(render(Panel())) is False
    clock[0] += 1
    assert d.show(render(Panel())) is True


def test_a_refused_upload_is_tried_once_more() -> None:
    bar = FakeBar(fail_uploads=1)
    assert Device(bar).show(render(Panel())) is True
    assert bar.calls == ["upload", "upload", "draw"]


def test_a_failed_push_raises_and_the_next_call_sends_the_frame() -> None:
    bar = FakeBar(fail_uploads=2)
    d = Device(bar)
    with pytest.raises(DeviceError, match="Failed to open file"):
        d.show(render(Panel()))
    assert bar.drawn is None
    assert d.show(render(Panel())) is True


def test_play_sends_every_frame_and_clear_removes_only_our_drawing() -> None:
    bar = FakeBar()
    d = Device(bar)
    d.play([render(Panel(runway_min=n)) for n in (3, 2, 1)])
    assert bar.calls == ["upload", "draw"] * 3
    d.clear()
    assert bar.cleared == {"application_name": device.APP}
    assert d.show(render(Panel(runway_min=1))) is True  # cleared, so the same frame goes again


def test_every_repeats_the_result_until_the_interval_or_the_day_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import tools.bar as bar_tool

    clock = [0.0]
    monkeypatch.setattr(bar_tool.time, "monotonic", lambda: clock[0])
    seen: list[datetime] = []

    def fetch(now: datetime) -> list[dict]:
        seen.append(now)
        return [{"n": len(seen)}]

    cached = every(300, fetch)
    monday, tuesday = datetime(2026, 11, 16, 9), datetime(2026, 11, 17, 0, 1)
    assert cached(monday) == cached(monday) == [{"n": 1}]
    clock[0] = 299
    assert cached(monday) == [{"n": 1}]
    clock[0] = 300
    assert cached(monday) == [{"n": 2}]
    assert cached(tuesday) == [{"n": 3}]


def test_every_repeats_an_error_without_calling_again(monkeypatch: pytest.MonkeyPatch) -> None:
    import tools.bar as bar_tool

    clock = [0.0]
    monkeypatch.setattr(bar_tool.time, "monotonic", lambda: clock[0])
    calls = []

    def fetch(now: datetime) -> list[dict]:
        calls.append(now)
        if len(calls) == 1:
            raise PermissionError("no calendar scope")
        return []

    cached = every(300, fetch)
    now = datetime(2026, 11, 16, 9)
    for _ in range(3):
        with pytest.raises(PermissionError):
            cached(now)
    assert len(calls) == 1
    clock[0] = 300
    assert cached(now) == []


# --- sidebar pills ---------------------------------------------------------------------------


def test_pills_name_each_workspaces_characters_and_turn_green_where_to_start() -> None:
    from dataclasses import replace

    from lib.busybar.scenes import Waiting
    from lib.busybar.sprites import PALETTE
    from tools.bar import pills

    panel = Panel(
        waiting=[
            Waiting("A", True, 45, who="BLIP", takes_min=30, workspace="workspace:8"),
            Waiting("B", True, 1, who="B4", takes_min=2, workspace="workspace:1"),
            Waiting("C", False, 1, who="ZIP", workspace="workspace:1"),
            Waiting("D", False, 1, who="BOOP"),  # not in cmux: no pill
        ],
        runway_min=10,
    )
    hex_of = lambda key: "#{:02x}{:02x}{:02x}".format(*PALETTE[key])  # noqa: E731
    assert pills(panel) == {
        "workspace:8": ("Blip", hex_of("D")),  # 30 minutes do not fit in 10
        "workspace:1": ("B4 · Zip", hex_of("G")),  # B4's 2 do: start there
    }
    heads_down = pills(replace(panel, countdown=("FOCUS", 40)))
    assert {colour for _, colour in heads_down.values()} == {hex_of("D")}
    assert pills(Panel()) == {}


def test_dealt_with_counts_sessions_that_left_the_queue_but_not_a_cmux_outage() -> None:
    from lib.busybar.scenes import Waiting
    from tools.bar import dealt_with

    boop, blip, zip_ = (Waiting(n, False, 1, who=n) for n in ("BOOP", "BLIP", "ZIP"))
    before = Panel(waiting=[boop, blip, zip_])
    assert dealt_with(None, before) == 0  # first read: nothing to compare with
    assert dealt_with(before, Panel(waiting=[blip], working=["BOOP"])) == 2
    assert dealt_with(before, Panel(cmux_ok=False)) == 0  # unreadable is not empty
    assert dealt_with(Panel(cmux_ok=False), Panel(waiting=[boop])) == 0


def test_cleared_count_starts_over_each_day_and_survives_a_bad_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import timedelta

    from tools import bar as bar_tool

    monkeypatch.setattr(bar_tool, "CLEARED_FILE", tmp_path / "cleared.json")
    today = datetime(2026, 1, 5, 9, 30).astimezone()
    tomorrow = today + timedelta(days=1)
    assert bar_tool.load_cleared(today) == 0
    assert bar_tool.add_cleared(today, 2) == 2
    assert bar_tool.add_cleared(today, 1) == bar_tool.load_cleared(today) == 3
    assert bar_tool.load_cleared(tomorrow) == 0  # each morning starts with an empty floor
    assert bar_tool.add_cleared(tomorrow, 1) == 1
    (tmp_path / "cleared.json").write_text("not json")
    assert bar_tool.load_cleared(tomorrow) == 0


def test_sync_pills_touches_only_what_changed(monkeypatch: pytest.MonkeyPatch) -> None:
    from lib import cmux
    from tools.bar import PILL, sync_pills

    calls: list[tuple] = []
    monkeypatch.setattr(cmux, "workspace_refs", lambda: ["workspace:1", "workspace:2"])
    monkeypatch.setattr(cmux, "set_status", lambda *a: calls.append(("set", *a)))
    monkeypatch.setattr(cmux, "clear_status", lambda *a: calls.append(("clear", *a)))

    first = {"workspace:1": ("Boop", "#38d048")}
    shown = sync_pills(first, None)  # nothing known: clear the rest, set ours
    assert sorted(calls) == [
        ("clear", "workspace:2", PILL),
        ("set", "workspace:1", PILL, "Boop", "#38d048"),
    ]
    calls.clear()
    assert sync_pills(first, shown) == first and calls == []  # unchanged: no cmux calls
    aged = {"workspace:1": ("Boop", "#f85820")}
    shown = sync_pills(aged, shown)
    assert calls == [("set", "workspace:1", PILL, "Boop", "#f85820")]
    calls.clear()
    sync_pills({}, shown)
    assert calls == [("clear", "workspace:1", PILL)]


def test_sync_pills_ignores_a_workspace_that_was_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    from lib import cmux
    from tools.bar import sync_pills

    def gone(*_: str) -> None:
        raise cmux.CmuxError("workspace not found")

    monkeypatch.setattr(cmux, "clear_status", gone)
    assert sync_pills({}, {"workspace:9": ("Boop", "#38d048")}) == {}


def test_load_cast_reads_the_saved_characters_and_survives_a_bad_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tools.bar as bar_tool

    monkeypatch.setattr(bar_tool, "CAST_FILE", tmp_path / "cast.json")
    assert bar_tool.load_cast() == {}  # no file yet
    bar_tool.CAST_FILE.write_text('{"session-a": "BOOP"}')
    assert bar_tool.load_cast() == {"session-a": "BOOP"}
    for bad in ("not json", "[1, 2]"):
        bar_tool.CAST_FILE.write_text(bad)
        assert bar_tool.load_cast() == {}


def test_only_one_daemon_holds_the_lock(tmp_path: Path) -> None:
    from tools.bar import hold_lock

    lock = tmp_path / "daemon.lock"
    first = hold_lock(lock, wait=False)
    with pytest.raises(BlockingIOError):
        hold_lock(lock, wait=False)
    first.close()  # the first daemon stops
    hold_lock(lock, wait=False).close()


def test_a_device_error_reads_the_same_on_every_attempt() -> None:
    class Unreachable(FakeBar):
        def assets_upload(self, *_: object) -> None:
            import uuid

            raise OSError(f"[Errno 65] No route to host | POST /x | request_id={uuid.uuid4()}")

    messages = set()
    for _ in range(3):
        with pytest.raises(DeviceError) as caught:
            Device(Unreachable()).show(render(Panel()))
        messages.add(str(caught.value))
    assert messages == {"Busy Bar: OSError: [Errno 65] No route to host"}


def test_force_sends_an_unchanged_frame_again() -> None:
    bar = FakeBar()
    d, frame = Device(bar), render(Panel(runway_min=12))
    d.show(frame)
    assert not d.show(frame) and d.show(frame, force=True)
    assert bar.calls == ["upload", "draw", "upload", "draw"]
