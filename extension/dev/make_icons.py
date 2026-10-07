#!/usr/bin/env python3
"""Draw the TanayOS Verify icon (dark rounded tile, orbit ring, planet + core) as PNGs.

Pure stdlib (zlib + struct), 4x4 supersampled for anti-aliasing. PIL isn't installed in the repo venv.
Usage: python3 extension/dev/make_icons.py   → writes extension/icons/icon{16,32,48,128}.png
"""
from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "icons"
BG = (11, 12, 16)
TILE = (22, 24, 32)
ACCENT = (124, 156, 255)
CORE = (236, 236, 241)
SS = 4  # supersampling factor


def rounded_rect_inside(x: float, y: float, s: float, r: float) -> bool:
    cx = min(max(x, r), s - r)
    cy = min(max(y, r), s - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def sample(x: float, y: float, s: float) -> tuple[float, float, float, float]:
    """Color (rgb 0-255, alpha 0-1) at point (x, y) in a size-s icon."""
    if not rounded_rect_inside(x, y, s, s * 0.22):
        return (0, 0, 0, 0.0)
    c = s / 2
    dx, dy = x - c, y - c
    d = math.hypot(dx, dy)
    # Subtle radial tile gradient.
    t = min(1.0, d / (s * 0.7))
    col = tuple(TILE[i] * (1 - t) + BG[i] * t for i in range(3))
    ring_r = s * 0.30
    ring_w = max(s * 0.07, 1.3)
    if abs(d - ring_r) <= ring_w / 2:
        col = ACCENT
    # Planet on the ring at ~ -40deg (upper right).
    a = math.radians(-40)
    px, py = c + ring_r * math.cos(a), c + ring_r * math.sin(a)
    pr = s * 0.12
    if math.hypot(x - px, y - py) <= pr + ring_w * 0.6:
        col = TILE  # gap around the planet
    if math.hypot(x - px, y - py) <= pr:
        col = CORE
    if d <= s * 0.09:
        col = ACCENT
    return (*col, 1.0)


def render(size: int) -> bytes:
    rows = []
    for py in range(size):
        row = bytearray([0])  # filter: none
        for px in range(size):
            r = g = b = a = 0.0
            for sy in range(SS):
                for sx in range(SS):
                    cr, cg, cb, ca = sample(px + (sx + 0.5) / SS, py + (sy + 0.5) / SS, size)
                    r += cr * ca
                    g += cg * ca
                    b += cb * ca
                    a += ca
            n = SS * SS
            if a:
                row += bytes((round(r / a), round(g / a), round(b / a), round(255 * a / n)))
            else:
                row += b"\0\0\0\0"
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for size in (16, 32, 48, 128):
        (OUT / f"icon{size}.png").write_bytes(render(size))
        print("wrote", OUT / f"icon{size}.png")


if __name__ == "__main__":
    main()
