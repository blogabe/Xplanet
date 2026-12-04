"""Bounded RGBA sprites for the independent earthquake cluster layer."""
import hashlib
import math
from pathlib import PurePosixPath
import struct
import zlib

from .config import QUAKE_CLUSTER_IMAGES
from .errors import FeedError

MARKER_HEADER = b"# TotalMarker earthquake cluster layer\n"
MAX_CIRCLE_COUNT = 1024
ASSET_LIMIT = 1024 * 1024


def _chunk(kind, data):
    return (struct.pack(">I", len(data)) + kind + data
            + struct.pack(">I", zlib.crc32(kind + data)))


def cluster_sprite(count, size, color):
    if not 1 <= count <= MAX_CIRCLE_COUNT:
        raise FeedError("Earthquake cluster exceeds the supported drawing size")
    radius = math.ceil(math.sqrt(count)) + 1
    step = .52 * size
    points = sorted(
        ((step * (x + y / 2), step * y * math.sqrt(3) / 2)
         for x in range(-radius, radius + 1) for y in range(-radius, radius + 1)),
        key=lambda point: (round(math.hypot(*point), 8), point[1], point[0]),
    )[:count]
    half_x = math.ceil(max(abs(x) for x, _ in points) + size / 2)
    half_y = math.ceil(max(abs(y) for _, y in points) + size / 2)
    width, height = 2 * half_x, 2 * half_y
    # Each circle uses the same brush; the PNG captures source-over overlap.
    xx, yy = size / 2, size / 2
    core = tuple(bytes.fromhex(color[2:]))
    edge = tuple(round(c * .53) for c in core)
    brush = []
    for y in range(size):
        for x in range(size):
            distance = math.hypot(x + .5 - xx, y + .5 - yy)
            coverage = max(0, min(1, xx - distance))
            if coverage:
                rim = max(0, min(1, distance - (xx - 2)))
                rgb = tuple(round(c + rim * (e - c)) for c, e in zip(core, edge))
                brush.append((x, y, rgb, round(coverage * (163 + rim * 53))))
    pix = bytearray(width * height * 4)
    for x, y in points:
        left, top = round(x + half_x - xx), round(y + half_y - yy)
        for bx, by, rgb, alpha in brush:
            i = ((top + by) * width + left + bx) * 4
            old = pix[i + 3] * (255 - alpha) / 255
            combined = old + alpha
            if combined:
                pix[i:i + 4] = bytes(
                    [round((c * alpha + p * old) / combined)
                     for c, p in zip(rgb, pix[i:i + 3])] + [round(combined)]
                )
    stride = 4 * width
    rows = b"".join(b"\0" + pix[i:i + stride] for i in range(0, len(pix), stride))
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + _chunk(b"IDAT", zlib.compress(rows)) + _chunk(b"IEND", b""))


def cluster_layer(groups, options):
    assets = {}
    rows = []
    counts = [sum(m < options.minimum for m in g.magnitudes) for g in groups]
    if len(groups) > 256 or sum(counts) * options.clusters_size_px ** 2 > 12_000_000:
        raise FeedError("Earthquake cluster overlay exceeds the supported drawing size")
    icons = {}
    for g, count in zip(groups, counts):
        icon = "none"
        if count:
            if count not in icons:
                art = cluster_sprite(count, options.clusters_size_px, options.clusters_color)
                digest = hashlib.sha256(art).hexdigest()
                path = PurePosixPath(QUAKE_CLUSTER_IMAGES) / (digest + ".png")
                assets[str(path)] = art
                icons[count] = str(PurePosixPath(*path.parts[1:]))
            icon = icons[count]
        rows.append(f'{g.anchor.lat:.6f} {g.anchor.lon:.6f} "{g.count} quakes" '
                    f'image={icon} align=Below color=0xBA9B90\n')
    return MARKER_HEADER + "".join(rows).encode(), assets
