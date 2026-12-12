"""Offline meteor viewing geometry, driven by the scene's effective UTC."""
from dataclasses import dataclass
from datetime import datetime, timezone
from math import acos, asin, atan2, cos, degrees, isfinite, pi, radians, sin, sqrt
from pathlib import Path
import re
import tomllib

from .errors import FeedError
from .marker_text import encode_marker_lines, quoted_label

CATALOG_PATH = Path(__file__).parent / "data" / "meteor-imo-2026.toml"
CATALOG_LIMIT = 64 * 1024
HIGH = sin(radians(30))
DARK = sin(radians(12))
IRIS = "0xB2A4F2"
IRIS_DIM = "0x776AA9"
IRIS_LABEL = "0xE4DAFF"
YEAR_SECONDS = 366 * 86400


@dataclass(frozen=True)
class Shower:
    name: str
    active_from: datetime
    active_until: datetime
    ra_deg: float
    dec_deg: float


@dataclass(frozen=True)
class Catalog:
    edition: int
    showers: tuple[Shower, ...]

    def active_at(self, at):
        if at.year != self.edition:
            raise CatalogCoverageError("No reviewed IMO meteor calendar for the scene's UTC year")
        return tuple(shower for shower in self.showers
                     if shower.active_from <= at < shower.active_until)


@dataclass(frozen=True)
class Overlay:
    markers: bytes
    arcs: bytes
    count: int


def utc(at):
    if not isinstance(at, datetime) or not at.tzinfo or at.utcoffset() is None:
        raise FeedError("Meteor geometry requires a timezone-aware scene clock")
    return at.astimezone(timezone.utc)


def _coordinate(value, lo, hi):
    if (type(value) not in (int, float) or not lo <= value <= hi
            or not isfinite(value)):
        raise FeedError("Meteor catalog coordinate is outside its valid range")
    return float(value)


def parse_catalog(raw):
    if len(raw) > CATALOG_LIMIT:
        raise FeedError("Meteor catalog exceeds its size limit")
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError):
        raise FeedError("Meteor catalog is not valid UTF-8 TOML") from None
    if set(data) != {"schema", "edition", "publisher", "source", "showers"}:
        raise FeedError("Meteor catalog fields are incomplete or unsupported")
    if type(data["schema"]) is not int or data["schema"] != 1:
        raise FeedError("Meteor catalog schema is unsupported")
    edition = data["edition"]
    if type(edition) is not int or not 2000 <= edition <= 2099:
        raise FeedError("Meteor catalog edition is invalid")
    if (data["publisher"] != "International Meteor Organization"
            or data["source"] != f"https://www.imo.net/files/meteor-shower/cal{edition}.pdf"):
        raise FeedError("Meteor catalog is not pinned to an IMO edition")
    rows = data["showers"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 16:
        raise FeedError("Meteor catalog must contain between one and sixteen reviewed showers")
    showers, names = [], set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {
                "name", "active_from", "active_until", "ra_deg", "dec_deg"}:
            raise FeedError("Meteor catalog row fields are incomplete or unsupported")
        name = row["name"]
        if (not isinstance(name, str)
                or not re.fullmatch(r"[A-Za-z][A-Za-z0-9 '-]{0,63}", name)
                or name.casefold() in names):
            raise FeedError("Meteor catalog shower name is invalid or duplicated")
        start, end = utc(row["active_from"]), utc(row["active_until"])
        if not (0 < (end - start).total_seconds() < YEAR_SECONDS
                and start.year <= edition <= end.year):
            raise FeedError("Meteor catalog activity interval is invalid")
        ra = _coordinate(row["ra_deg"], 0, 360)
        if ra == 360:
            raise FeedError("Meteor catalog right ascension must be below 360 degrees")
        showers.append(Shower(name, start, end, ra, _coordinate(row["dec_deg"], -90, 90)))
        names.add(name.casefold())
    return Catalog(edition, tuple(showers))


def load_catalog(path=CATALOG_PATH):
    try:
        with path.open("rb") as source:
            return parse_catalog(source.read(CATALOG_LIMIT + 1))
    except OSError:
        raise FeedError("Cannot read the pinned meteor catalog") from None


@dataclass(frozen=True)
class CalendarWindow:
    editions: tuple[Catalog, ...]

    def active_at(self, at):
        if not any(catalog.edition == at.year for catalog in self.editions):
            raise CatalogCoverageError("No reviewed IMO meteor calendar for the scene's UTC year")
        return tuple(shower for catalog in self.editions for shower in catalog.showers
                     if shower.active_from <= at < shower.active_until)


# Include only reviewed editions; a catalog-only launcher update extends
# coverage without changing the renderer. The following edition may describe
# the December start of a shower that peaks in January.
EDITIONS = (2026, 2027)


class CatalogCoverageError(FeedError):
    """The requested UTC year has no reviewed catalog, not a refresh failure."""


def load_for_time(scene_time):
    year = utc(scene_time).year
    if year not in EDITIONS:
        raise CatalogCoverageError("No reviewed IMO meteor calendar for the scene's UTC year")
    editions = (year,) if year + 1 not in EDITIONS else (year, year + 1)
    catalogs = []
    for edition in editions:
        catalog = load_catalog(CATALOG_PATH.with_name(f"meteor-imo-{edition}.toml"))
        if catalog.edition != edition:
            raise FeedError("Meteor catalog edition does not match its filename")
        catalogs.append(catalog)
    return CalendarWindow(tuple(catalogs))


def vector(lat, lon):
    a, b = radians(lat), radians(lon)
    return cos(a) * cos(b), cos(a) * sin(b), sin(a)


def dot(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def cross(a, b):
    x, y, z = a
    u, v, w = b
    return y * w - z * v, z * u - x * w, x * v - y * u


def unit(a):
    norm = sqrt(dot(a, a))
    return tuple(x / norm for x in a)


def mix(a, b, x, y):
    return tuple(x * i + y * j for i, j in zip(a, b, strict=True))


def earth_vectors(at, ra, dec):
    days = (utc(at) - datetime(2000, 1, 1, 12, tzinfo=timezone.utc)).total_seconds() / 86400
    sidereal = (280.46061837 + 360.98564736629 * days) % 360
    # USNO approximate apparent solar coordinates:
    # https://aa.usno.navy.mil/faq/sun_approx
    anomaly = radians((357.529 + 0.98560028 * days) % 360)
    ecliptic = radians((280.459 + 0.98564736 * days
                        + 1.915 * sin(anomaly) + 0.020 * sin(2 * anomaly)) % 360)
    obliquity = radians(23.439 - 0.00000036 * days)
    sun_ra = degrees(atan2(cos(obliquity) * sin(ecliptic), cos(ecliptic)))
    sun_dec = degrees(asin(sin(obliquity) * sin(ecliptic)))
    return vector(dec, ra - sidereal), vector(-sun_dec, sun_ra - sidereal + 180)


def _lat_lon(point):
    return degrees(asin(max(-1, min(1, point[2])))), degrees(atan2(point[1], point[0]))


def _coords(point):
    lat, lon = _lat_lon(point)
    return f"{lat:.5f} {lon:.5f}"


def boundary(axis, limit, other, constraint):
    """Clip short segments of a small circle to the other cap analytically."""
    u = unit(cross(axis, (0, 0, 1) if abs(axis[2]) < .99 else (0, 1, 0)))
    v = cross(axis, u)
    span = sqrt(1 - limit * limit)
    a, b = span * dot(u, other), span * dot(v, other)
    height = constraint - limit * dot(axis, other)
    amplitude = sqrt(a * a + b * b)
    if amplitude < 1e-12:
        if height > 0:
            return
        start, width = 0., 2 * pi
    elif height >= amplitude:
        return
    elif height <= -amplitude:
        start, width = 0., 2 * pi
    else:
        radius = acos(height / amplitude)
        start, width = atan2(b, a) - radius, 2 * radius
    count = max(1, int(width * 180 / pi + 1))

    def point(t):
        return mix(axis, mix(u, v, cos(t), sin(t)), limit, span)

    for i in range(count):
        yield point(start + i * width / count), point(start + (i + 1) * width / count)


def leading_edge(radiant, anti_sun):
    """Return the first westward boundary crossing from a central interior point."""
    # Normalized interpolation gives candidate points along the short great
    # circle between cap centers. Use the max-clearance point like the preview.
    if dot(radiant, anti_sun) <= -0.999999:
        return None
    anchors = (unit(mix(radiant, anti_sun, 1 - i / 20, i / 20)) for i in range(21))

    def margin(point):
        return min(dot(point, radiant) - HIGH, dot(point, anti_sun) - DARK)

    anchor = max(anchors, key=margin)
    if margin(anchor) <= 0:
        return None
    lat, lon = _lat_lon(anchor)
    for step in range(1, 361):
        if margin(vector(lat, lon - step)) >= 0:
            continue
        a, b = step - 1, step
        for _ in range(25):
            midpoint = (a + b) / 2
            if margin(vector(lat, lon - midpoint)) >= 0:
                a = midpoint
            else:
                b = midpoint
        return vector(lat, lon - a)
    return None


def short_segment(head, edges):
    outer, inner = cos(radians(17)), cos(radians(9))
    for a, b in edges:
        proximity = min(dot(a, head), dot(b, head))
        if proximity >= outer:
            yield a, b, IRIS if proximity >= inner else IRIS_DIM, 3 if proximity >= inner else 2


def render(catalog, scene_time):
    """Return an attributed native pair, or None if no viewing zone is drawn."""
    at = utc(scene_time)
    active = catalog.active_at(at)
    if not active:
        return None
    sources = (catalog,) if isinstance(catalog, Catalog) else catalog.editions
    editions = ", ".join(str(source.edition) for source in sources
                         if any(shower in active for shower in source.showers))
    header = (f"# Source: International Meteor Organization (IMO) - www.imo.net; "
              f"calendar edition(s): {editions}; modeled viewing geometry at {at.isoformat()}")
    markers, arcs = [header], [header]
    for shower in active:
        radiant, dark = earth_vectors(at, shower.ra_deg, shower.dec_deg)
        head = leading_edge(radiant, dark)
        if head is None:
            continue
        edges = (*boundary(radiant, HIGH, dark, DARK), *boundary(dark, DARK, radiant, HIGH))
        segments = tuple(short_segment(head, edges))
        if not segments:
            continue
        markers.append(f"{_coords(head)} {quoted_label(shower.name)} "
                       f"align=right symbolsize=5 color={IRIS_LABEL} fontrole=accent")
        arcs.extend(f"{_coords(a)} {_coords(b)} color={rgb} thickness={width}"
                    for a, b, rgb, width in segments)
    if len(markers) == 1:
        return None
    return Overlay(encode_marker_lines(markers), encode_marker_lines(arcs), len(markers) - 1)
