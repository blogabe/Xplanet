"""Refresh an explicitly selected file pair with the native frame's UTC."""
from contextlib import contextmanager
from datetime import UTC, datetime
import json
from pathlib import Path
import sys
import tomllib

from .config import load
from .errors import TotalMarkerError
from .features.meteor import ARC, JOURNAL, MARKER, refresh_locked
from .paths import RootFS
from .state import load_meteor_state


def selected(args, launcher_root):
    """Only mutable project Earth scenes explicitly listing meteor files."""
    try:
        index = args.index("--scene") + 1
        root = Path(args[args.index("--project-root") + 1]).resolve(strict=True)
        if root != launcher_root.resolve(strict=True):
            return None
        scene = Path(args[index]).resolve(strict=True).relative_to(root)
        fs = RootFS(root)
        raw = fs.read(scene.as_posix(), 1024 * 1024)
        if raw is None:
            return None
        document = json.loads(raw) if scene.suffix == ".json" else tomllib.loads(raw.decode())
        body = document.get("target", {}).get("body", document.get("camera", {}).get("body", "earth"))
        layers = document.get("layers", {})
        if (body.lower() != "earth" or document.get("replay") is not None
                or not (MARKER in layers.get("markers", ()) or ARC in layers.get("arcs", ()))):
            return None
        return fs, document
    except (AttributeError, IndexError, OSError, TotalMarkerError, TypeError, ValueError):
        # Parsing, validation, and unrelated overlays remain renderer-owned.
        return None


def utc_arg(value):
    if not isinstance(value, str) or not value.endswith("Z") or len(value) != 20:
        raise ValueError("Meteor scene clock must use YYYY-MM-DDTHH:MM:SSZ")
    parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    return parsed.replace(tzinfo=UTC)


@contextmanager
def frame_args(args, launcher_root, now):
    selected_scene = selected(args, launcher_root)
    if selected_scene is None:
        yield args, None, False
        return
    fs, document = selected_scene
    config = "config/totalmarker.toml"
    settings = load(fs, config if (fs.root / config).exists() else None)
    if not settings.meteor.enabled and not (fs.root / JOURNAL).exists():
        # An existing user output with the same name is not meteor ownership.
        if not any((fs.root / path).exists() for path in (MARKER, ARC)) or not (
            load_meteor_state(fs, settings.meteor.state)["products"].get("meteor")
        ):
            yield args, None, False
            return
    effective = list(args)
    file_time = None
    if "--live" in args:
        # The native --at grammar uses whole UTC seconds. Take that timestamp
        # once instead of letting the producer and renderer sample separately.
        clock = now.astimezone(UTC).replace(microsecond=0)
        index = args.index("--live")
        effective[index:index + 1] = ["--at", clock.isoformat().replace("+00:00", "Z")]
    elif "--at" in args:
        clock = utc_arg(args[args.index("--at") + 1])
    else:
        fixed = document.get("clock", {}).get("utc")
        if fixed is None:
            # The native file-output CLI normally samples the clock itself.
            # Its caller can instead supply a private fixed-clock scene copy.
            clock = now.astimezone(UTC).replace(microsecond=0)
            file_time = clock.isoformat().replace("+00:00", "Z")
        else:
            clock = utc_arg(fixed)
    with fs.lock(settings.lock, timeout=5):
        result = refresh_locked(fs, settings, scene_time=clock)
        if result.outcome == "failed":
            print(f"Xplanet meteor overlay: {result.message}", file=sys.stderr)
        if result.outcome != "unavailable":
            # Keep published inputs paired until the renderer consumes them.
            yield effective, file_time, False
            return
    # The uncovered year has no pair to render. Omit its scene references so
    # the renderer also stays quiet about missing files.
    yield effective, file_time, True
