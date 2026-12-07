"""Edit replay cues without rewriting unrelated authored TOML."""

from copy import deepcopy
import json
import math
import re
import tomllib

from .declarative import source_bytes
from .replay import timeline_time


MAX_CUES = 1_000


def _parse(text):
    source_bytes(text)
    try:
        doc = tomllib.loads(text)
    except (ValueError, RecursionError) as exc:
        raise ValueError("Correct the scene TOML before editing replay cues.") from exc
    if not isinstance(doc.get("replay", {}), dict):
        raise ValueError("Replay cues must be in a [replay] table.")
    return doc


def _rows(doc, key):
    rows = doc.get("replay", {}).get(key, [])
    if not isinstance(rows, list) or len(rows) > MAX_CUES:
        raise ValueError(f"replay.{key} must contain no more than {MAX_CUES:,} ordered cues.")
    dates = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("utc"), str):
            raise ValueError(f"Each replay.{key} cue needs a quoted UTC time.")
        dates.append(timeline_time(row["utc"]))
    if any(a >= b for a, b in zip(dates, dates[1:])):
        raise ValueError(f"replay.{key} UTC times must be strictly increasing.")
    return rows, dates


def _label(value):
    if (
        not isinstance(value, str)
        or not value.strip()
        or not value.isprintable()
        or len(value.encode("utf-8")) > 128
    ):
        raise ValueError(
            "Enter a chapter label of at most 128 UTF-8 bytes, without control characters."
        )
    return value


def chapters(text):
    rows, _ = _rows(_parse(text), "chapters")
    return [(row["utc"], _label(row.get("label"))) for row in rows]


def _degrees(value, maximum, name):
    try:
        number = float(value)
    except ValueError:
        number = math.nan
    if not -maximum <= number <= maximum:
        raise ValueError(f"{name} must be in [-{maximum}, {maximum}] degrees.")
    return number


def insert_cue(text, utc, *, label="", latitude="", longitude=""):
    """Insert a chapter and/or geographic keyframe, changing no other value."""
    utc = utc.strip()
    instant = timeline_time(utc)
    label, latitude, longitude = label.strip(), latitude.strip(), longitude.strip()
    if not label and not latitude and not longitude:
        raise ValueError("Enter a chapter label or both camera coordinates.")
    if bool(latitude) != bool(longitude):
        raise ValueError("A camera keyframe needs both latitude and longitude.")

    doc = _parse(text)
    expected = deepcopy(doc)
    changes = []
    if label:
        changes.append(("chapters", {"utc": utc, "label": _label(label)}))
    if latitude:
        camera = doc.get("camera", {})
        if not isinstance(camera, dict) or any(
            key in camera for key in ("observer_body", "observer_track", "local_solar_time_hours")
        ):
            raise ValueError(
                "Geographic keyframes need a body-fixed camera, not an observer track, body, or local solar time."
            )
        changes.append(
            (
                "camera",
                {
                    "utc": utc,
                    "latitude_deg": _degrees(latitude, 90, "Latitude"),
                    "longitude_deg": _degrees(longitude, 360, "Longitude"),
                },
            )
        )
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    for key, cue in changes:
        rows, dates = _rows(doc, key)
        if instant in dates:
            raise ValueError(
                f"There is already a replay.{key} cue at that time. Edit it in the TOML."
            )
        if len(rows) >= MAX_CUES:
            raise ValueError(f"replay.{key} already has {MAX_CUES:,} cues.")
        target = sum(date < instant for date in dates)
        expected.setdefault("replay", {}).setdefault(key, []).insert(target, cue)
        block = [f"[[replay.{key}]]{newline}"] + [
            f"{k} = {json.dumps(v, ensure_ascii=False)}{newline}" for k, v in cue.items()
        ]
        if target == len(rows):
            if lines and not lines[-1].endswith(("\n", "\r")):
                lines[-1] += newline
            lines.extend([newline, *block])
        else:
            pattern = re.compile(rf"^[ \t]*\[\[replay\.{key}\]\][ \t]*(?:#.*)?$")
            headers = [
                index for index, line in enumerate(lines) if pattern.fullmatch(line.rstrip("\r\n"))
            ]
            if len(headers) != len(rows):
                raise ValueError(f"Edit the nonstandard replay.{key} layout in the TOML.")
            index = headers[target]
            lines[index:index] = [*block, newline]
    result = "".join(lines)
    if _parse(result) != expected:
        raise ValueError("This replay layout cannot be edited safely. Edit the TOML directly.")
    return result
