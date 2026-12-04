"""A 72x16 grid of palette keys, with sprite and text drawing and PNG export."""

from __future__ import annotations

import struct
import zlib

from lib.busybar.sprites import BIG, HEIGHT, PALETTE, TINY, WIDTH, rows


class Canvas:
    """One panel frame. Pixels are palette keys; 'K' is off."""

    def __init__(self) -> None:
        self.px: list[list[str]] = [["K"] * WIDTH for _ in range(HEIGHT)]

    def blit(self, art: str, x: int, y: int, swap: dict[str, str] | None = None) -> None:
        """Draw sprite art with its top-left corner at (x, y).

        `swap` recolours keys, e.g. {"B": "G"}; the key "*" recolours every lit pixel.
        """
        swap = swap or {}
        for dy, line in enumerate(rows(art)):
            for dx, key in enumerate(line):
                if key == ".":
                    continue
                key = swap.get("*", swap.get(key, key))
                if 0 <= x + dx < WIDTH and 0 <= y + dy < HEIGHT:
                    self.px[y + dy][x + dx] = key

    def text(self, s: str, x: int, y: int, color: str, big: bool = False) -> int:
        """Draw text left-aligned at (x, y) and return the x just past it."""
        font = BIG if big else TINY
        for ch in s.upper() if not big else s:
            glyph = font.get(ch, font["?"])
            self.blit(glyph, x, y, {"#": color})
            x += len(rows(glyph)[0]) + 1
        return x

    def text_right(self, s: str, right: int, y: int, color: str, big: bool = False) -> int:
        """Draw text so its last pixel column is `right`; return the x where it starts."""
        x = right + 1 - text_width(s, big)
        self.text(s, x, y, color, big)
        return x

    def to_rgb(self) -> list[list[tuple[int, int, int]]]:
        return [[PALETTE[k] for k in row] for row in self.px]

    def to_ascii(self) -> str:
        """Palette keys with '.' for off, for tests and quick inspection."""
        return "\n".join("".join("." if k == "K" else k for k in row) for row in self.px)

    def to_ansi(self) -> str:
        """Truecolor half-blocks for a terminal: 72 columns by 8 lines."""
        rgb = self.to_rgb()
        lines = []
        for y in range(0, HEIGHT, 2):
            cells = (
                f"\x1b[38;2;{t[0]};{t[1]};{t[2]}m\x1b[48;2;{b[0]};{b[1]};{b[2]}m▀"
                for t, b in zip(rgb[y], rgb[y + 1], strict=True)
            )
            lines.append("".join(cells) + "\x1b[0m")
        return "\n".join(lines)

    def to_png(self, scale: int = 1, gap: int = 0) -> bytes:
        """Encode as PNG. `scale` enlarges each pixel; `gap` leaves dark lines between them."""
        out_rows = []
        for row in self.to_rgb():
            line = bytearray()
            for r, g, b in row:
                lit = bytes((r, g, b)) * (scale - gap)
                line += lit + bytes(3 * gap)
            for i in range(scale):
                out_rows.append(bytes(len(line)) if i >= scale - gap else bytes(line))
        return _png(out_rows, WIDTH * scale, HEIGHT * scale)


def text_width(s: str, big: bool = False) -> int:
    """Pixel width of `s` as `Canvas.text` draws it (no trailing gap)."""
    font = BIG if big else TINY
    chars = s if big else s.upper()
    return sum(len(rows(font.get(ch, font["?"]))[0]) + 1 for ch in chars) - 1 if s else 0


def _png(pixel_rows: list[bytes], width: int, height: int) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    raw = b"".join(b"\x00" + r for r in pixel_rows)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )
