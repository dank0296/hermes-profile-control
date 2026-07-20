#!/usr/bin/env python3
import struct, zlib
from pathlib import Path

def chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

def write_png(path, w, h, rgba_fn):
    rows = []
    for y in range(h):
        row = bytearray([0])
        for x in range(w):
            r, g, b, a = rgba_fn(x, y, w, h)
            row.extend([r, g, b, a])
        rows.append(bytes(row))
    raw = b"".join(rows)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    data = b"".join(
        [
            b"\x89PNG\r\n\x1a\n",
            chunk(b"IHDR", ihdr),
            chunk(b"IDAT", zlib.compress(raw, 9)),
            chunk(b"IEND", b""),
        ]
    )
    Path(path).write_bytes(data)

def color_at(x, y, w, h):
    cx, cy = w / 2, h / 2
    dx, dy = x - cx, y - cy
    dist = (dx * dx + dy * dy) ** 0.5
    maxr = w * 0.36
    t = max(0.0, 1.0 - dist / maxr)
    r, g, b = 11, 18, 32
    if t > 0:
        gr = int(61 + (31 - 61) * ((x + y) / (2 * w)))
        gg = int(126 + (157 - 126) * ((x + y) / (2 * w)))
        gb = int(255 + (99 - 255) * ((x + y) / (2 * w)))
        ar = (40 + 90 * t) / 255.0
        r = int(r * (1 - ar) + gr * ar)
        g = int(g * (1 - ar) + gg * ar)
        b = int(b * (1 - ar) + gb * ar)
    if abs(x - cx) < w * 0.03 and abs(y - cy) < h * 0.28:
        r, g, b = 226, 232, 240
    if dist < w * 0.05:
        r, g, b = 255, 255, 255
    if abs(y - (cy - h * 0.08)) < h * 0.04 and w * 0.18 < abs(x - cx) < w * 0.28:
        if x < cx:
            r, g, b = 125, 211, 252
        else:
            r, g, b = 134, 239, 172
    return (r, g, b, 255)

def main():
    out = Path(__file__).resolve().parent.parent / "public" / "icons"
    out.mkdir(parents=True, exist_ok=True)
    for name, size in [
        ("icon-192.png", 192),
        ("icon-512.png", 512),
        ("icon-512-maskable.png", 512),
        ("apple-touch-icon.png", 180),
    ]:
        path = out / name
        write_png(path, size, size, color_at)
        print("wrote", name, path.stat().st_size)

if __name__ == "__main__":
    main()
