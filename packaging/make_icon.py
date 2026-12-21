"""Draw packaging/cardwright.ico: the extension's card icon (extension/icon.svg) at 16 to 256 px,
for Cardwright.exe and its tray icon. Standard library only.

    uv run python packaging/make_icon.py
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

OUT = Path(__file__).resolve().parent / "cardwright.ico"
CARD, INK = (0x5F, 0xC4, 0xA4), (0x1D, 0x3B, 0x33)
SS = 4  # samples per pixel side, for smooth edges


def inside_rrect(x, y, x0, y0, w, h, r):
    if not (x0 <= x <= x0 + w and y0 <= y <= y0 + h):
        return False
    cx = min(max(x, x0 + r), x0 + w - r)
    cy = min(max(y, y0 + r), y0 + h - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def inside_line(x, y, x0, x1, yc, half):  # a horizontal line with round caps
    cx = min(max(x, x0), x1)
    return (x - cx) ** 2 + (y - yc) ** 2 <= half * half


def color_at(x, y):
    """x, y in the svg's 48-unit box; None = transparent."""
    if not inside_rrect(x, y, 9, 4, 30, 40, 4):
        return None
    if inside_rrect(x, y, 13, 8, 22, 20, 2) or inside_line(x, y, 15, 33, 34, 1.5) or inside_line(x, y, 15, 27, 39, 1.5):
        return INK
    return CARD


def png(size: int) -> bytes:
    rows = []
    for py in range(size):
        row = bytearray([0])
        for px in range(size):
            acc, n = [0, 0, 0], 0
            for sy in range(SS):
                for sx in range(SS):
                    c = color_at((px + (sx + .5) / SS) * 48 / size, (py + (sy + .5) / SS) * 48 / size)
                    if c:
                        n += 1
                        for i in range(3):
                            acc[i] += c[i]
            row += bytes([acc[0] // n, acc[1] // n, acc[2] // n, 255 * n // (SS * SS)] if n else [0, 0, 0, 0])
        rows.append(bytes(row))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b""))


def main() -> None:
    sizes = [16, 20, 24, 32, 48, 64, 256]
    images = [png(s) for s in sizes]
    head = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    entries = b""
    for s, img in zip(sizes, images):
        entries += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(img), offset)
        offset += len(img)
    OUT.write_bytes(head + entries + b"".join(images))
    print(f"wrote {OUT} ({OUT.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
