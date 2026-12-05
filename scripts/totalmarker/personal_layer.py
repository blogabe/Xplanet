"""Convert explicitly supplied private geographic points to a local Xplanet marker file."""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, DecimalException
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .errors import FeedError
from .marker_text import encode_marker_lines, quoted_label

MAX_INPUT_BYTES = 256 * 1024
MAX_POINTS = 128
LABEL_BYTES = 160
STEP = Decimal("0.000001")
SLUG = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?")
ZONE = re.compile(r"(?:[A-Za-z0-9_+-]+/)+[A-Za-z0-9_+-]+")
TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
RENDERER_TZDIR = Path("/usr/share/zoneinfo")


@dataclass(frozen=True)
class Point:
    key: str
    latitude: str
    longitude: str
    label: str
    zone: ZoneInfo | None


def utc(value: str) -> datetime:
    if TIMESTAMP.fullmatch(value) is None:
        raise ValueError("expected YYYY-MM-DDTHH:MM:SSZ")
    return datetime.fromisoformat(value)


def coordinate(value: object, limit: int, field: str) -> str:
    if type(value) not in (int, Decimal):
        raise ValueError(f"{field} must be a JSON number")
    number = Decimal(value)
    if not number.is_finite() or not -limit <= number <= limit:
        raise ValueError(f"{field} must be between -{limit} and {limit}")
    microdegrees = number.quantize(STEP)
    if number != microdegrees:
        raise ValueError(f"{field} must not be more precise than one microdegree")
    return "0" if not microdegrees else format(microdegrees, "f").rstrip("0").rstrip(".")


def timezone(value: object) -> ZoneInfo:
    if (
        not isinstance(value, str)
        or len(value) > 64
        or (value != "UTC" and ZONE.fullmatch(value) is None)
        or value.startswith(("right/", "posix/"))
    ):
        raise ValueError("time_zone must be UTC or a portable IANA name")
    try:
        return ZoneInfo(value)
    except ZoneInfoNotFoundError as error:
        raise ValueError("time_zone was not found in installed IANA data") from error


def point(value: object) -> Point:
    required = {"id", "latitude_deg", "longitude_deg", "label"}
    if not isinstance(value, dict) or set(value) not in (required, required | {"time_zone"}):
        raise ValueError("expected id, latitude_deg, longitude_deg, label and optional time_zone")
    key, label = value["id"], value["label"]
    if not isinstance(key, str) or SLUG.fullmatch(key) is None:
        raise ValueError("id must be a lowercase ASCII slug of at most 64 bytes")
    if (
        not isinstance(label, str)
        or not label
        or label != label.strip()
        or any(not ch.isprintable() for ch in label)
        or any(ch in label for ch in '"\\')
        or len(label.encode("utf-8")) > LABEL_BYTES
    ):
        raise ValueError(
            "label must be printable text without quotes or backslashes (1–160 UTF-8 bytes)"
        )
    return Point(
        key=key,
        latitude=coordinate(value["latitude_deg"], 90, "latitude_deg"),
        longitude=coordinate(value["longitude_deg"], 180, "longitude_deg"),
        label=label,
        zone=timezone(value["time_zone"]) if "time_zone" in value else None,
    )


def unique_fields(fields: list[tuple[str, object]]) -> dict:
    out = {}
    for key, value in fields:
        if key in out:
            raise ValueError("duplicate JSON key in personal layer")
        out[key] = value
    return out


def invalid_number(_: str) -> None:
    raise ValueError("non-finite JSON numbers are not allowed")


def parse(source: bytes) -> list[Point]:
    if len(source) > MAX_INPUT_BYTES:
        raise ValueError("personal layer input exceeds 256 KiB")
    try:
        value = json.loads(
            source.decode("utf-8"),
            parse_float=Decimal,
            parse_constant=invalid_number,
            object_pairs_hook=unique_fields,
        )
    except (RecursionError, UnicodeError, json.JSONDecodeError, DecimalException) as error:
        raise ValueError("personal layer must be bounded UTF-8 JSON") from error
    if (
        not isinstance(value, dict)
        or set(value) != {"schema_version", "points"}
        or type(value["schema_version"]) is not int
        or value["schema_version"] != 1
    ):
        raise ValueError("expected personal layer schema_version 1 and points")
    values = value["points"]
    if not isinstance(values, list) or len(values) > MAX_POINTS:
        raise ValueError("points must be an array with at most 128 entries")
    keys = set()
    points = []
    for i, entry in enumerate(values, start=1):
        try:
            row = point(entry)
            if row.key in keys:
                raise ValueError("duplicate point id")
        except (ValueError, UnicodeError) as error:
            raise ValueError(f"point {i}: {error}") from error
        keys.add(row.key)
        points.append(row)
    return sorted(points, key=lambda row: row.key)


def marker_bytes(points: list[Point], at: datetime | None = None) -> bytes:
    lines = ["# Private personal points; generated from explicitly supplied coordinates."]
    for row in points:
        label = row.label
        options = " color=0xE6EEF5 align=right symbolsize=3"
        if row.zone is not None:
            if at is None:
                if not (RENDERER_TZDIR / row.zone.key).is_file():
                    raise ValueError(
                        "dynamic marker zones require renderer zoneinfo; use --at to freeze"
                    )
                options += f' timezone="{row.zone.key}"'
                label = label.replace("%", "%%") + " %H:%M %Z"
            else:
                local = at.astimezone(row.zone)
                label += local.strftime(" %H:%M %Z")
        lines.append(f"{row.latitude} {row.longitude} {quoted_label(label)}{options}")
    return encode_marker_lines(lines)


def load(path: Path) -> list[Point]:
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("personal layer input must be a regular file, not a link")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("personal layer input must be a regular file")
        return parse(stream.read(MAX_INPUT_BYTES + 1))


def publish(source: Path, destination: Path, data: bytes) -> None:
    try:
        info = destination.lstat()
    except FileNotFoundError:
        pass
    else:
        if not stat.S_ISREG(info.st_mode) or destination.samefile(source):
            raise ValueError("output must not be a symlink, special file, or the input")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=destination.parent, prefix=".xplanet-personal-", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("points", type=Path, help="One explicitly supplied private JSON document")
    parser.add_argument("--output", type=Path, required=True, help="Explicit local marker file")
    parser.add_argument("--at", type=utc, help="Freeze clocks at a whole-second UTC instant")
    opt = parser.parse_args(argv)
    try:
        points = load(opt.points)
        publish(opt.points, opt.output, marker_bytes(points, opt.at))
    except (OSError, ValueError, OverflowError, FeedError) as error:
        # OS errors can contain account information in paths. Authored labels
        # and geographic coordinates are never echoed from this CLI.
        detail = error.strerror if isinstance(error, OSError) else str(error)
        print(f"personal layer: {detail}", file=sys.stderr)
        return 2
    print(f"Wrote a private marker layer ({len(points)} points).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
