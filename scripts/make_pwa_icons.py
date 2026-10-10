"""TanayOS PWA icons: the sidebar Logo (two orbit rings, white core, blue moon) on #07080b. Pure stdlib."""
import math, struct, sys, zlib
from pathlib import Path

OUT = Path(sys.argv[1])
BG = (7, 8, 11)
TILE_HI = (20, 22, 30)
WHITE = (236, 236, 241)
BLUE = (124, 156, 255)
SS = 3

def over(dst, src, a):
    return tuple(dst[i] * (1 - a) + src[i] * a for i in range(3))

def sample(x, y, s, rounded, logo):
    if rounded:
        r = s * 0.225
        cx = min(max(x, r), s - r); cy = min(max(y, r), s - r)
        if (x - cx) ** 2 + (y - cy) ** 2 > r * r:
            return (0, 0, 0, 0.0)
    c = s / 2
    d0 = math.hypot(x - c, y - c)
    t = min(1.0, d0 / (s * 0.72))
    col = tuple(TILE_HI[i] * (1 - t) + BG[i] * t for i in range(3))
    u = logo * s / 24  # logo units (24-unit viewBox, like components/shell/logo.tsx)
    lx, ly = (x - c) / u + 12, (y - c) / u + 12
    d = math.hypot(lx - 12, ly - 12)
    w = 1.0  # stroke width in logo units
    if abs(d - 10) <= w / 2: col = over(col, WHITE, 0.25)
    if abs(d - 6) <= w / 2: col = over(col, WHITE, 0.5)
    if d <= 2.2: col = WHITE
    if math.hypot(lx - 20.5, ly - 8) <= 2.0: col = over(col, BG, 1)  # small gap around the moon
    if math.hypot(lx - 20.5, ly - 8) <= 1.4: col = BLUE
    return (*col, 1.0)

def render(size, rounded, logo):
    rows = []
    for py in range(size):
        row = bytearray([0])
        for px in range(size):
            r = g = b = a = 0.0
            for sy in range(SS):
                for sx in range(SS):
                    cr, cg, cb, ca = sample(px + (sx + .5) / SS, py + (sy + .5) / SS, size, rounded, logo)
                    r += cr * ca; g += cg * ca; b += cb * ca; a += ca
            row += bytes((round(r / a), round(g / a), round(b / a), round(255 * a / SS / SS))) if a else b"\0\0\0\0"
        rows.append(bytes(row))
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b"")

OUT.mkdir(parents=True, exist_ok=True)
for name, size, rounded, logo in [
    ("icon-192.png", 192, True, 0.66),
    ("icon-512.png", 512, True, 0.66),
    ("icon-maskable-192.png", 192, False, 0.52),
    ("icon-maskable-512.png", 512, False, 0.52),
    ("apple-touch-icon.png", 180, False, 0.62),
]:
    (OUT / name).write_bytes(render(size, rounded, logo)); print("wrote", name)
