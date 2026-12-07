"""Generate the small, offline April 8, 2024 replay qualification project."""

import argparse
from pathlib import Path
import struct
import zlib

from .scene_cues import insert_cue

SCENE = """# Synthetic textures and the renderer's analytic Sun/Moon model.
schema_version = 1
[target]
body = "earth"

[camera]
projection = "globe"
latitude_deg = 20.0
longitude_deg = -106.0
radius_percent = 43

[clock]
utc = "2024-04-08T15:40:00Z"
seed = 91

[maps]
day = "maps/day.png"
night = "maps/night.png"

[layers]
star_frequency = 0.0

[layers.grid]
major = 6
minor = 2
color = [93, 112, 132]

[output]
width = 720
height = 480
transparent = true
"""

CUES = (
    ("2024-04-08T15:40:00Z", "Before first global contact", "20", "-106"),
    ("2024-04-08T18:17:18Z", "Greatest eclipse (NASA cue)", "25.2867", "-104.1383"),
    ("2024-04-08T18:40:00Z", "Shadow over central Texas", "31.7367", "-97.3433"),
    ("2024-04-08T19:00:00Z", "Shadow over central North America", "37.3450", "-89.7433"),
    ("2024-04-08T21:20:00Z", "After last global contact", "47", "-68"),
)


def _png(rgb):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    width, height = 1440, 720
    return b"\x89PNG\r\n\x1a\n" + (
        chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress((b"\0" + bytes(rgb) * width) * height, level=9))
        + chunk(b"IEND", b"")
    )


def make_fixture(root):
    root = Path(root)
    root.mkdir()
    (root / "config").mkdir()
    (root / "maps").mkdir()
    scene = SCENE
    for utc, title, lat, lon in CUES:
        scene = insert_cue(scene, utc, label=title, latitude=lat, longitude=lon)
    path = root / "config/eclipse.scene.toml"
    path.write_text(scene, encoding="utf-8", newline="\n")
    (root / "maps/day.png").write_bytes(_png((184, 209, 224)))
    (root / "maps/night.png").write_bytes(_png((15, 29, 54)))
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory; must not exist")
    args = parser.parse_args()
    try:
        print(make_fixture(args.output))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
