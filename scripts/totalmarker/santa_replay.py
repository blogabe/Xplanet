"""Render the offline Santa replay in its own project."""
from __future__ import annotations

import argparse
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import tomllib

PROJECT = Path(__file__).resolve().parents[2]
DURATION = 24 * 60 * 60
FRAME_INTERVAL = 60
WIDTH, HEIGHT = 1440, 720
ROUTE = Path("config/replays/santa/route.toml")
WORLD = Path("maps/world/world.200412.3x5400x2700.png")
HEAD = ' "Santa" align={align} symbolsize=6 color=0xffecb3 fontrole=accent\n'
TRAIL_COLORS = ("0x56dce5", "0xffd26d", "0xf791c6", "0x82dba4")

SCENE = """schema_version = 1
[target]
body = "earth"

[camera]
projection = "rectangular"
longitude_deg = 0

[clock]
utc = "{utc}"

[maps]
day = "earth.png"

[output]
width = {width}
height = {height}

[layers]
markers = ["santa-marker.txt"]
arcs = ["santa-trail.txt"]
"""


@dataclass(frozen=True)
class Place:
    lat: float
    lon: float


@dataclass(frozen=True)
class Stop:
    elapsed: int
    departure: int
    place: Place


@dataclass(frozen=True)
class Frame:
    head: Place
    trail: tuple[tuple[Place, Place], ...]
    trail_phases: tuple[int, ...]


def read_route(path: Path) -> tuple[Stop, ...]:
    with path.open("rb") as source:
        route = tomllib.load(source)
    values = route.get("stops")
    if not isinstance(values, list) or not 2 <= len(values) <= 512:
        raise ValueError("Santa route needs 2 to 512 stops")
    stops = []
    last = -1
    for row in values:
        if not isinstance(row, dict) or set(row) != {"seconds", "departure_seconds", "latitude", "longitude"}:
            raise ValueError("Santa stops must have arrival and departure offsets and coordinates")
        elapsed, depart, lat, lon = (row[key] for key in
                                    ("seconds", "departure_seconds", "latitude", "longitude"))
        if (type(elapsed) is not int or type(depart) is not int
                or not last < elapsed <= depart <= 48 * 60 * 60
                or (stops and elapsed < stops[-1].departure)
                or type(lat) not in (int, float) or not -90 <= lat <= 90
                or type(lon) not in (int, float) or not -180 < lon < 180):
            raise ValueError("Invalid or unordered Santa route stop")
        stops.append(Stop(elapsed, depart, Place(lat, lon)))
        last = elapsed
    if stops[0].elapsed != 0 or stops[-1].departure != last:
        raise ValueError("Santa route must begin at zero and end on arrival")
    return tuple(stops)


def utc(instant: datetime) -> datetime:
    if instant.utcoffset() is None:
        raise ValueError("Santa replay requires a timezone-aware clock")
    return instant.astimezone(UTC)


def season_window(year: int) -> tuple[datetime, datetime]:
    return (datetime(year, 12, 24, 10, tzinfo=UTC),
            datetime(year, 12, 25, 10, tzinfo=UTC))


def in_season(instant: datetime) -> bool:
    instant = utc(instant)
    start, end = season_window(instant.year)
    return start <= instant < end


def longitude_delta(start: float, end: float) -> float:
    return (end - start + 180) % 360 - 180


def interpolate(a: Place, b: Place, fraction: float) -> Place:
    lon = a.lon + fraction * longitude_delta(a.lon, b.lon)
    return Place(a.lat + fraction * (b.lat - a.lat), (lon + 180) % 360 - 180)


def seam_segments(a: Place, b: Place) -> tuple[tuple[Place, Place], ...]:
    """Split a short longitude crossing rather than joining across the map."""
    if a == b:
        return ()
    delta = longitude_delta(a.lon, b.lon)
    end = a.lon + delta
    if -180 <= end <= 180:
        return ((a, Place(b.lat, end)),)
    seam = 180 if end > 180 else -180
    lat = a.lat + (b.lat - a.lat) * (seam - a.lon) / delta
    pairs = ((a, Place(lat, seam)), (Place(lat, -seam), b))
    return tuple(pair for pair in pairs if pair[0] != pair[1])


def frame_at(instant: datetime, route: tuple[Stop, ...]) -> Frame | None:
    instant = utc(instant)
    start, end = season_window(instant.year)
    if not start <= instant < end:
        return None
    # Replay the source's proportions in the same worldwide window each year.
    elapsed = (instant - start).total_seconds() * route[-1].elapsed / DURATION
    j = bisect_right([stop.elapsed for stop in route], elapsed) - 1
    a, b = route[j:j + 2]
    head = a.place
    if elapsed > a.departure:
        fraction = (elapsed - a.departure) / (b.elapsed - a.departure)
        head = interpolate(a.place, b.place, fraction)
    traveled = [stop.place for stop in route[:j + 1]] + [head]
    arcs, phases = [], []
    for index, (p, q) in enumerate(zip(traveled, traveled[1:])):
        segments = seam_segments(p, q)
        phase = len(TRAIL_COLORS) * route[index].elapsed // route[-1].elapsed
        arcs.extend(segments)
        phases.extend([phase] * len(segments))
    return Frame(head, tuple(arcs), tuple(phases))


def coordinates(place: Place) -> str:
    return f"{place.lat:.7f} {place.lon:.7f}"


def prepare(project: Path, assets: Path) -> None:
    # Copy only the known December texture, keeping authored paths inside the
    # isolated renderer project on macOS, Linux, and Windows.
    shutil.copyfile(assets / WORLD, project / "earth.png")


def write_overlays(project: Path, frame: Frame) -> None:
    # Keep the label inward near the right seam rather than wrapping it.
    align = "left" if frame.head.lon > 90 else "right"
    (project / "santa-marker.txt").write_text(
        coordinates(frame.head) + HEAD.format(align=align), encoding="ascii"
    )
    (project / "santa-trail.txt").write_text(
        "".join(f"{coordinates(a)} {coordinates(b)} color={TRAIL_COLORS[phase]} thickness=2\n"
                for (a, b), phase in zip(frame.trail, frame.trail_phases)),
        encoding="ascii",
    )


def scene_at(project: Path, instant: datetime, frame: Frame) -> Path:
    write_overlays(project, frame)
    scene = project / "scene.toml"
    scene.write_text(SCENE.format(
        utc=utc(instant).isoformat(timespec="seconds").replace("+00:00", "Z"),
        width=WIDTH, height=HEIGHT,
    ), encoding="ascii")
    return scene


def verify_png(path: Path) -> None:
    with path.open("rb") as image:
        header = image.read(24)
    if (len(header) != 24 or header[:8] != b"\x89PNG\r\n\x1a\n"
            or header[12:16] != b"IHDR" or struct.unpack(">II", header[16:24]) != (WIDTH, HEIGHT)):
        raise ValueError("Renderer did not produce the expected Santa replay PNG")


def render(renderer: Path, project: Path, output: Path, instant: datetime, frame: Frame) -> None:
    scene = scene_at(project, instant, frame)
    subprocess.run(
        [str(renderer), "--scene", scene.name, "--output", "frame.png"],
        cwd=project, check=True, timeout=50,
    )
    ready = project / "frame.png"
    verify_png(ready)
    ready.replace(output)


def find_renderer(path: str | None, assets: Path) -> Path:
    if path:
        renderer = Path(path).expanduser()
    else:
        bundled = assets / "bin/xplanet2"
        windows = assets / "xplanet2.exe"
        installed = shutil.which("xplanet2")
        renderer = next((p for p in (bundled, windows) if p.is_file()), None)
        if renderer is None and installed:
            renderer = Path(installed)
        if renderer is None:
            raise ValueError("No bundled or PATH renderer; pass --renderer")
    if not renderer.is_file():
        raise ValueError("Renderer must be an existing executable file")
    return renderer.resolve()


def replay(
    output_dir: Path, *, assets: Path, renderer: Path, watch: bool,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    instant = utc(now())
    start, end = season_window(instant.year)
    if not start <= instant < end:
        if not watch or instant >= end:
            print("Santa replay is inactive. Window: December 24 10:00 to December 25 10:00 UTC.")
            return 0
        print("Waiting for the Santa replay to start December 24 at 10:00 UTC.", flush=True)
        while instant < start:
            sleep(min(FRAME_INTERVAL, (start - instant).total_seconds()))
            instant = utc(now())
        if instant >= end:
            return 0
    route = read_route(assets / ROUTE)
    output_dir.mkdir(mode=0o700)  # Never borrow an existing directory.
    output = output_dir / "santa-replay.png"
    try:
        with tempfile.TemporaryDirectory(prefix=".frame-", dir=output_dir) as tmp:
            project = Path(tmp)
            prepare(project, assets)
            while start <= instant < end and (frame := frame_at(instant, route)):
                render(renderer, project, output, instant, frame)
                print(output, flush=True)
                if not watch:
                    break
                sleep(max(0, min(FRAME_INTERVAL, (end - utc(now())).total_seconds())))
                instant = utc(now())
    finally:
        if watch:
            output.unlink(missing_ok=True)
    if watch:
        print("Santa replay is inactive; the replay PNG was removed.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, prog="scripts/xplanet.sh santa")
    parser.add_argument("--output-dir", required=True, type=Path, help="new directory for the replay")
    parser.add_argument("--watch", action="store_true", help="keep updating until the replay ends")
    parser.add_argument("--renderer", help="override the bundled or PATH xplanet2 executable")
    args = parser.parse_args()
    try:
        return replay(args.output_dir.expanduser().absolute(), assets=PROJECT,
                      renderer=find_renderer(args.renderer, PROJECT), watch=args.watch)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Santa replay: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
