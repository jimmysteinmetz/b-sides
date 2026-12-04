"""The Bar's buttons, wheel and switch, read from its status stream on a background thread.

Firmware 1.4.1 reports every press, wheel step and switch move on `/api/status/ws`, in every
switch position, while the Bar's own screens also act on them (Start in BUSY starts its own
timer; APPS and SETTINGS scroll their menus). Only in CUSTOM are the controls left alone, so
the daemon acts on them only there. The switch is reported only when it moves, so until the
first move its position is unknown and taken to be CUSTOM, where it normally sits.
"""

from __future__ import annotations

import asyncio
import queue
import threading

from busylib.features.input_events import InputEvent, input_events

from lib.busybar.device import ADDR

RETRY_S = 5  # wait between attempts while the Bar is unplugged or the Mac has just woken


class Controls:
    def __init__(self, addr: str = ADDR) -> None:
        self._events: queue.Queue[InputEvent] = queue.Queue()
        threading.Thread(
            target=lambda: asyncio.run(self._listen(addr)), name="bar-input", daemon=True
        ).start()

    def get(self, timeout: float) -> InputEvent | None:
        """The next input event, or None if nothing happens within `timeout` seconds."""
        try:
            return self._events.get(timeout=max(0.0, timeout))
        except queue.Empty:
            return None

    async def _listen(self, addr: str) -> None:
        from busylib import AsyncBusyBar

        bar = AsyncBusyBar(addr, timeout=5)
        while True:
            try:
                async for msg in bar.stream_status_ws():
                    if isinstance(msg, dict):
                        for event in input_events(msg):
                            self._events.put(event)
            except Exception:  # unplugged, asleep, or a dropped stream (pings catch dead ones)
                pass
            await asyncio.sleep(RETRY_S)
