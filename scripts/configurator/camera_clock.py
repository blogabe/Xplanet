"""Lossless edits for the planar camera and authored clock controls."""

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
import json
import math
import re
import tomllib

from .declarative import source_bytes

# The projections accepted by the authored renderer.
PROJECTIONS = (
    "globe",
    "ancient",
    "azimuthal",
    "bonne",
    "equal_area",
    "gnomonic",
    "hemisphere",
    "icosagnomonic",
    "lambert",
    "mercator",
    "mollweide",
    "orthographic",
    "peters",
    "polyconic",
    "rectangular",
    "tsc",
)
# Mirror SceneCamera::can_set_radius for the authored projection names.
RADIUS_UNSUPPORTED = frozenset({"lambert", "mercator", "rectangular"})
COORDINATES = ("latitude_deg", "longitude_deg")
HEADER = re.compile(r"^[ \t]*\[(?P<name>camera|clock)\][ \t]*(?P<comment>#.*)?$")
SCALAR = r"""(?:"[^"\\]*"|'[^']*'|[+-]?(?:[0-9][0-9.eE_+-]*|inf|nan))"""
RENDERED_CLOCK = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", re.ASCII)


@dataclass(frozen=True)
class Controls:
    projection: str
    latitude: str
    longitude: str
    live: bool
    utc: str
    has_radius: bool = False


def _document(text):
    source_bytes(text)
    try:
        parsed = tomllib.loads(text)
    except (ValueError, RecursionError) as exc:
        raise ValueError("Correct the TOML before using Camera & time.") from exc
    camera, clock = parsed.get("camera", {}), parsed.get("clock")
    if not isinstance(camera, dict) or (
        clock is not None and (not isinstance(clock, dict) or not isinstance(clock.get("utc"), str))
    ):
        raise ValueError("Use an ordinary [camera] and [clock] table, or edit the TOML directly.")
    return parsed


def _controls(doc):
    camera, clock = doc.get("camera", {}), doc.get("clock")
    projection = camera.get("projection", "globe")
    if projection not in PROJECTIONS:
        raise ValueError("Correct the unsupported projection in the TOML first.")
    coordinates = []
    for key in COORDINATES:
        val = camera.get(key)
        if val is not None and type(val) not in (int, float):
            raise ValueError("Correct the camera coordinates in the TOML first.")
        coordinates.append("" if val is None else str(val))
    return Controls(
        projection,
        *coordinates,
        clock is None,
        "" if clock is None else clock["utc"],
        has_radius="radius_percent" in camera,
    )


def read_controls(text):
    return _controls(_document(text))


def _coordinate(value, label, low, high):
    if not value.strip():
        return None
    try:
        result = float(value)
    except ValueError:
        result = math.nan
    if not low <= result <= high:
        raise ValueError(f"{label} must be between {low} and {high} degrees, or blank.")
    return result


def _check_utc(utc):
    if not RENDERED_CLOCK.fullmatch(utc):
        raise ValueError("Enter fixed UTC as YYYY-MM-DDTHH:MM:SSZ.")
    try:
        datetime.strptime(utc, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        raise ValueError("Enter a valid UTC date and time.") from None
    return utc


def _table(lines, name):
    headers = [
        index
        for index, line in enumerate(lines)
        if (header := HEADER.fullmatch(line.rstrip("\r\n"))) and header["name"] == name
    ]
    if len(headers) != 1:
        raise ValueError(f"Edit the nonstandard [{name}] layout directly in the TOML.")
    start = headers[0]
    stop = next(
        (i for i in range(start + 1, len(lines)) if lines[i].lstrip(" \t").startswith("[")),
        len(lines),
    )
    return start, stop


def _without_value(match, newline):
    return match["indent"] + match["comment"] + newline if match["comment"] else ""


def _patch_table(lines, name, original, changes, newline, *, remove=False):
    if original is None:
        if lines and not lines[-1].endswith(("\n", "\r")):
            lines[-1] += newline
        if lines and lines[-1].strip():
            lines.append(newline)
        lines.extend(
            [f"[{name}]{newline}", *(f"{k} = {json.dumps(v)}{newline}" for k, v in changes.items())]
        )
        return

    start, stop = _table(lines, name)
    added = []
    for key, value in changes.items():
        if key not in original:
            if value is not None:
                added.append(f"{key} = {json.dumps(value)}{newline}")
            continue
        pattern = re.compile(
            rf"^(?P<indent>[ \t]*)(?P<key>{key}[ \t]*=[ \t]*)"
            rf"(?P<value>{SCALAR})(?P<space>[ \t]*)(?P<comment>#.*)?(?P<end>\r?\n)?$"
        )
        matches = [(i, m) for i in range(start + 1, stop) if (m := pattern.fullmatch(lines[i]))]
        if len(matches) != 1:
            raise ValueError(f"Edit the nonstandard {name}.{key} value directly in the TOML.")
        index, match = matches[0]
        lines[index] = (
            _without_value(match, match["end"] or "")
            if value is None
            else match["indent"]
            + match["key"]
            + json.dumps(value)
            + match["space"]
            + (match["comment"] or "")
            + (match["end"] or "")
        )
    if remove:
        comment = HEADER.fullmatch(lines[start].rstrip("\r\n"))["comment"]
        lines[start] = comment + newline if comment else ""
    elif added:
        if not lines[start].endswith(("\n", "\r")):
            lines[start] += newline
        lines[start + 1 : start + 1] = added


def patch_controls(text, edited, *, clear_radius=False):
    """Preserve all bytes outside the selected scalar edits and clock table header."""
    doc = _document(text)
    old = _controls(doc)
    expected = deepcopy(doc)
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)

    if edited.projection not in PROJECTIONS:
        raise ValueError("Choose a supported projection.")
    changes = {}
    if edited.projection != old.projection:
        changes["projection"] = edited.projection
    if edited.projection in RADIUS_UNSUPPORTED and old.has_radius:
        if not clear_radius:
            raise ValueError(
                f"{edited.projection.title()} cannot use camera.radius_percent. "
                "Choose another projection or explicitly clear the radius in this draft."
            )
        changes["radius_percent"] = None
    for key, val, prev, label, low, high in zip(
        COORDINATES,
        (edited.latitude, edited.longitude),
        (old.latitude, old.longitude),
        ("Latitude", "Longitude"),
        (-90, -360),
        (90, 360),
        strict=True,
    ):
        if val.strip() != prev:
            changes[key] = _coordinate(val, label, low, high)
    if changes:
        camera = expected.setdefault("camera", {})
        for key, value in changes.items():
            if value is None:
                camera.pop(key, None)
            else:
                camera[key] = value
        _patch_table(lines, "camera", doc.get("camera"), changes, newline)

    if edited.live and not old.live:
        if doc["clock"].keys() != {"utc"}:
            raise ValueError(
                "Live clock cannot preserve extra [clock] settings. Edit those in TOML."
            )
        expected.pop("clock")
        _patch_table(lines, "clock", doc["clock"], {"utc": None}, newline, remove=True)
    elif not edited.live and (old.live or edited.utc != old.utc):
        utc = _check_utc(edited.utc)
        expected.setdefault("clock", {})["utc"] = utc
        _patch_table(lines, "clock", doc.get("clock"), {"utc": utc}, newline)

    patched = "".join(lines)
    if _document(patched) != expected:
        raise ValueError(
            "This TOML layout cannot be edited safely with the controls. Edit it directly."
        )
    return patched
