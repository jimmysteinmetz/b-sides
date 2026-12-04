"""Draw frames on the Busy Bar's front panel over its USB network link.

A frame goes up as one small PNG asset and is drawn with one image element. Every draw
carries a timeout, so if nothing redraws it the panel goes dark instead of showing a
stale number. Measured on firmware 1.0.2: an upload takes about 60 ms and a draw 30 ms.
Rechecked on 1.4.1 (device API 27.15.0): frames match pixel for pixel, and uploads no
longer fail back to back, though the gap is kept to pace one-shots.
"""

from __future__ import annotations

import math
import random
import struct
import time
from typing import Any

from lib.busybar.canvas import Canvas

ADDR = "10.0.4.20"  # the Bar's fixed address on its USB network interface
APP = "agent-queue"
FILE = "panel.png"
KEEP_S = 180  # a drawing removes itself this long after the last push
REFRESH_S = 60  # so an unchanged frame is pushed again this often
FRAME_GAP_S = 0.15  # the Bar refuses an upload that follows another more closely than this
SOUND = "snap.wav"  # the alligator's snap; the Bar takes raw 16-bit mono PCM at 44.1 kHz
RATE = 44100


def snap_pcm() -> bytes:
    """About a tenth of a second: two hard clacks of noise over a low thump, decaying fast."""
    noise = random.Random(7)
    samples = []
    for n in range(int(RATE * 0.11)):
        t = n / RATE
        v = 0.5 * math.sin(2 * math.pi * 90 * t) * math.exp(-t * 30)
        for start in (0.0, 0.035):  # upper jaw, then lower
            if t >= start:
                v += noise.uniform(-1, 1) * math.exp(-(t - start) * 220)
        samples.append(max(-1.0, min(1.0, v * 0.6)))
    return b"".join(struct.pack("<h", int(v * 32767)) for v in samples)


class DeviceError(RuntimeError):
    """The Bar is unplugged or refused a request."""


class Device:
    def __init__(self, bar: Any = None) -> None:
        if bar is None:
            from busylib import BusyBar

            bar = BusyBar(ADDR, timeout=5, max_retries=0)
        self._bar = bar
        self._sent: bytes | None = None
        self._sent_at = 0.0
        self._sound_up = False  # the snap is uploaded once per run

    def show(self, canvas: Canvas, force: bool = False) -> bool:
        """Put a frame on the front panel. Returns False when it is already there, unless
        `force`: the Bar's own Back button removes our drawing without saying so."""
        png = canvas.to_png()
        if not force and png == self._sent and time.monotonic() - self._sent_at < REFRESH_S:
            return False
        self._sent = None  # if the push fails, the next call tries again
        self._call(self._upload, png)
        self._call(
            self._bar.display_draw,
            {
                "application_name": APP,
                "elements": [
                    {
                        "id": "panel",
                        "type": "image",
                        "path": FILE,
                        "x": 0,
                        "y": 0,
                        "timeout": KEEP_S,
                    }
                ],
            },
        )
        self._sent, self._sent_at = png, time.monotonic()
        return True

    def play(self, frames: list[Canvas], holds: list[float] | None = None) -> None:
        """Show frames one after another: a one-shot. `holds` is how long to wait after each."""
        for i, frame in enumerate(frames):
            self.show(frame)
            time.sleep(FRAME_GAP_S if holds is None else holds[i])

    def snap(self) -> None:
        """Play the alligator's snap through the Bar's speaker, uploading it the first time."""
        if not self._sound_up:
            self._call(self._bar.assets_upload, APP, SOUND, snap_pcm())
            self._sound_up = True
        try:
            self._call(self._bar.audio_play, path=SOUND, application_name=APP)
        except DeviceError:
            self._sound_up = False  # the Bar may have restarted and lost it; upload again
            raise

    def clear(self) -> None:
        """Remove our drawing and leave the panel to the Bar."""
        self._sent = None
        self._call(self._bar.display_clear, application_name=APP)

    def _upload(self, png: bytes) -> None:
        try:
            self._bar.assets_upload(APP, FILE, png)
        except Exception:  # the Bar may still be reading the last frame; once more, then give up
            time.sleep(FRAME_GAP_S)
            self._bar.assets_upload(APP, FILE, png)

    def _call(self, fn: Any, *args: Any, **kwargs: Any) -> None:
        try:
            fn(*args, **kwargs)
        except Exception as exc:  # busylib and its HTTP layer raise several unrelated types
            # busylib appends " | request_id=..." and more; drop it so one fault reads the same
            # every time and the daemon logs it once.
            detail = str(exc).split(" | ")[0]
            raise DeviceError(f"Busy Bar: {type(exc).__name__}: {detail}") from exc
