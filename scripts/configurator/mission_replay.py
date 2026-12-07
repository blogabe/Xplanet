"""Build a self-contained offline player for a checksum-pinned mission."""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import tomllib

from .replay import timeline_time


MISSION = Path("config/replays/voyager-1")
TEMPLATE = Path(__file__).with_name("mission_player.html")
TRAJECTORY_LIMIT = 1024 * 1024
MANIFEST_LIMIT = 32 * 1024
MAX_STEPS = 10_000
MAX_SAMPLE_GAP = 8 * 86400
HEADER = ["utc_unix_seconds", "x_au", "y_au", "z_au"]


def _read(path, limit):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Expected a regular mission file: {path.name}.")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"Mission file exceeds its byte limit: {path.name}.")
    return data


def _text(value, limit):
    if not isinstance(value, str) or not value or len(value) > limit or not value.isprintable():
        raise ValueError("Invalid playback text.")
    return value


def _number(value, low, high):
    if type(value) not in (float, int) or not low <= value <= high:
        raise ValueError("Playback number outside its supported range.")
    return value


def _times(values, duration):
    times = [_number(value["play_s"], 0, duration) for value in values]
    if len(times) < 2 or times[0] != 0 or times[-1] != duration or sorted(set(times)) != times:
        raise ValueError("Playback times must increase from zero to the declared duration.")


def load_mission(folder):
    folder = Path(folder)
    doc = tomllib.loads(_read(folder / "mission.toml", MANIFEST_LIMIT).decode("utf-8"))
    if type(doc.get("schema_version")) is not int or doc["schema_version"] != 1:
        raise ValueError("Unsupported mission schema.")
    if doc["trajectory"] != "trajectory.tsv":
        raise ValueError("The mission must reference its adjacent trajectory.tsv.")
    raw = _read(folder / doc["trajectory"], TRAJECTORY_LIMIT)
    if hashlib.sha256(raw).hexdigest() != doc["trajectory_sha256"]:
        raise ValueError("The mission trajectory does not match its pin.")
    duration = _number(doc["duration_seconds"], 3, 1800)
    chapters = [
        {
            "utc": int(timeline_time(v["utc"]).timestamp()),
            "play_s": v["play_s"],
            "label": _text(v["label"], 100),
            "detail": _text(v["detail"], 500),
        }
        for v in doc["chapters"]
    ]
    camera = [
        {"play_s": v["play_s"], "extent_au": _number(v["extent_au"], 0.05, 1000)}
        for v in doc["camera"]
    ]
    _times(chapters, duration)
    _times(camera, duration)
    utc = [chapter["utc"] for chapter in chapters]
    if sorted(set(utc)) != utc:
        raise ValueError("Chapter UTC times must increase.")
    points = []
    rows = csv.reader(raw.decode("ascii").splitlines(), delimiter="\t")
    if next(rows, []) != HEADER:
        raise ValueError("Invalid trajectory header.")
    for row in rows:
        if len(row) != 4 or len(points) >= MAX_STEPS:
            raise ValueError("Invalid or oversized trajectory.")
        seconds, *vector = row
        sample = int(seconds)
        xyz = [float(v) for v in vector]
        if not all(math.isfinite(v) and abs(v) <= 1000 for v in xyz) or (
            points and not 0 < sample - points[-1][0] <= MAX_SAMPLE_GAP
        ):
            raise ValueError("Invalid trajectory position or gap.")
        points.append([sample, *xyz])
    if len(points) < 2 or not utc[0] <= points[0][0] < points[-1][0] == utc[-1]:
        raise ValueError(
            "The trajectory must cover the mission's plotted range through its finish."
        )
    if points[0][0] not in utc:
        raise ValueError(
            "The first track sample must have a chapter so the pre-track gap is explicit."
        )
    return {
        **{key: _text(doc[key], 240) for key in ("title", "subtitle", "frame", "source")},
        "duration": duration,
        "chapters": chapters,
        "camera": camera,
        "points": points,
        "source_url": _text(doc["source_url"], 240),
        "mission_url": _text(doc["mission_url"], 240),
    }


def write_player(folder, output):
    data = json.dumps(
        load_mission(folder), ensure_ascii=True, allow_nan=False, separators=(",", ":")
    )
    # Do not let a text field close the inert HTML script element.
    data = data.replace("<", "\\u003c")
    template = _read(TEMPLATE, 64 * 1024).decode("utf-8")
    token = "<!--MISSION_DATA-->"
    if template.count(token) != 1:
        raise ValueError("Mission player template is not usable.")
    with Path(output).open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(template.replace(token, data))
    return Path(output)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mission", type=Path, default=MISSION)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        print(write_player(args.mission, args.output))
    except (KeyError, TypeError, OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
