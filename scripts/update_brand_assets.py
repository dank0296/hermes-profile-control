#!/usr/bin/env python3
"""Generate simple navy H-shield PNG icons for the PWA."""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "public" / "icons"


def chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def write_png(path: Path, w: int, h: int, rgba_fn) -> None:
    rows = []
    for y in range(h):
        row = bytearray([0])
        for x in range(w):
            row.extend(rgba_fn(x, y, w, h))
        rows.append(bytes(row))
    raw = b"".join(rows)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def color_at(x, y, w, h):
    nx, ny = x / w, y / h
    cx, cy = 0.5, 0.48
    dx, dy = nx - cx, ny - cy
    r, g, b = 10, 20, 40
    if (dx * dx) / (0.34**2) + (dy * dy) / (0.40**2) <= 1:
        r, g, b = 13, 33, 63
        if 0.32 <= nx <= 0.40 and 0.32 <= ny <= 0.68:
            r = g = b = 255
        if 0.60 <= nx <= 0.68 and 0.32 <= ny <= 0.68:
            r = g = b = 255
        if 0.32 <= nx <= 0.68 and 0.46 <= ny <= 0.54:
            r = g = b = 255
    return (r, g, b, 255)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, size in [
        ("icon-192.png", 192),
        ("icon-512.png", 512),
        ("icon-512-maskable.png", 512),
        ("apple-touch-icon.png", 180),
    ]:
        write_png(OUT / name, size, size, color_at)
        print("ok", name)


if __name__ == "__main__":
    main()
