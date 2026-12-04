"""Find compact groups of catalog events without inventing a combined magnitude."""
from collections import defaultdict
from dataclasses import dataclass
from itertools import product
import math

from .errors import FeedError
from .quake_geojson import Quake

MEMBER_MAGNITUDE = 3.0
ANCHOR_MAGNITUDE = 4.0
MIN_MEMBERS = 3
WINDOW_SECONDS = 7 * 86400
RADIUS_KM = 15
MARKER_SPACING_KM = 50


# Cartesian unit vectors give the same distance across the dateline and at the poles.
def _chord(km):
    return 2 * math.sin(km / (2 * 6371.0088))


_CHORD = _chord(RADIUS_KM)
_SPACING = _chord(MARKER_SPACING_KM)
_NEIGHBORS = tuple(product((-1, 0, 1), repeat=3))


@dataclass(frozen=True)
class Cluster:
    anchor: Quake
    magnitudes: tuple[float, ...]

    @property
    def count(self):
        return len(self.magnitudes)


def _point(event):
    lat, lon = math.radians(event.lat), math.radians(event.lon)
    return math.cos(lat) * math.cos(lon), math.cos(lat) * math.sin(lon), math.sin(lat)


def find_clusters(events, generated_at):
    if generated_at is None:
        raise FeedError("Quake clusters require a feed generation time")
    buckets = defaultdict(list)
    anchors = []
    magnitudes = {}
    for event in events:
        if (event.kind != "earthquake" or event.magnitude < MEMBER_MAGNITUDE
                or not generated_at - WINDOW_SECONDS <= event.origin_at <= generated_at):
            continue
        magnitudes[event.id] = event.magnitude
        point = _point(event)
        cell = tuple(math.floor(axis / _CHORD) for axis in point)
        buckets[cell].append((event, point))
        if event.magnitude >= ANCHOR_MAGNITUDE:
            anchors.append((event, point, cell))
    anchors.sort(key=lambda row: (-row[0].magnitude, -row[0].origin_at, row[0].id))

    assigned = set()
    groups = []
    centers = defaultdict(list)
    for anchor, point, (x, y, z) in anchors:
        if anchor.id in assigned:
            continue
        display_cell = tuple(math.floor(axis / _SPACING) for axis in point)
        sx, sy, sz = display_cell
        if any(math.dist(point, neighbor) <= _SPACING
               for dx, dy, dz in _NEIGHBORS
               for neighbor in centers.get((sx + dx, sy + dy, sz + dz), ())):
            continue
        members = set()
        for dx, dy, dz in _NEIGHBORS:
            for event, neighbor in buckets.get((x + dx, y + dy, z + dz), ()):
                if event.id not in assigned and math.dist(point, neighbor) <= _CHORD:
                    members.add(event.id)
        if len(members) >= MIN_MEMBERS:
            centers[display_cell].append(point)
            assigned.update(members)
            groups.append(Cluster(anchor, tuple(sorted(magnitudes[key] for key in members))))
    return groups
