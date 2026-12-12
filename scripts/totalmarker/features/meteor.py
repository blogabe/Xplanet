"""Meteor publication under the existing TotalMarker lock."""
from dataclasses import dataclass
import hashlib

from ..errors import FeedError, StorageError
from ..config import MeteorOptions
from ..meteor_model import CatalogCoverageError, load_for_time, render, utc
from ..state import PairPublisher, load_meteor_state, validate_meteor_state

MARKER = MeteorOptions.marker
ARC = MeteorOptions.arc
JOURNAL = MeteorOptions.journal
DIGEST_KEYS = ("marker_sha256", "arc_sha256")


@dataclass(frozen=True)
class Result:
    outcome: str
    message: str
    count: int = 0


def _sha(raw):
    return None if raw is None else hashlib.sha256(raw).hexdigest()


def refresh(fs, settings, *, scene_time, catalog_reader=None):
    """Refresh within the same lock and recovery protocol as storms."""
    with fs.lock(settings.lock):
        return refresh_locked(fs, settings, scene_time=scene_time,
                              catalog_reader=catalog_reader)


def refresh_locked(fs, settings, *, scene_time, catalog_reader=None):
    """Caller holds settings.lock, including across a cooperating frame read."""
    enabled = settings.meteor.enabled
    stamp = utc(scene_time).isoformat() if enabled else None
    for path in (MARKER, ARC, settings.meteor.state, JOURNAL):
        fs.resolve(path, write=True, follow_symlinks=False)
    publisher = PairPublisher(fs, settings, "meteor", MARKER, ARC, *DIGEST_KEYS,
                              verify_ownership=True, state_path=settings.meteor.state,
                              state_validator=validate_meteor_state)
    publisher.recover()
    state = load_meteor_state(fs, settings.meteor.state)
    previous = state["products"].get("meteor", {})
    if not isinstance(previous, dict):
        raise StorageError("Invalid saved meteor state")
    if not enabled and not previous:
        return Result("unchanged", "Meteor overlay disabled")
    expected = tuple(previous.get(key) for key in DIGEST_KEYS)
    present = tuple(_sha(fs.read(path, publisher.LIMIT, follow_symlinks=False))
                    if fs.file_stat(path) else None for path in (MARKER, ARC))
    if any(actual not in (None, wanted) for actual, wanted in zip(present, expected, strict=True)):
        raise StorageError("Refusing to replace or remove an unverified meteor output")

    def withdraw():
        # An empty result is absence, never comment-only placeholders.
        if expected != (None, None):
            state["products"].pop("meteor", None)
            publisher.publish(state, None, remove=True, expected=expected)
        return "removed" if any(present) else "unchanged"

    if not enabled:
        return Result(withdraw(), "Meteor overlay disabled")
    try:
        overlay = render(catalog_reader() if catalog_reader else load_for_time(scene_time), scene_time)
    except CatalogCoverageError as error:
        withdraw()
        return Result("unavailable", str(error))
    except FeedError as error:
        # Pin the fallback to the same effective instant. A moving edge
        # from an earlier scene clock is not established for this scene.
        if (expected == present and all(present)
                and previous.get("scene_time") == stamp):
            return Result("failed", f"{error}; verified pair retained for this scene",
                          previous.get("count", 0))
        action = withdraw()
        return Result("failed", f"{error}; stale pair withdrawn" if action == "removed" else str(error))
    if overlay is None:
        return Result(withdraw(), "No active meteor viewing zone")
    new = (_sha(overlay.markers), _sha(overlay.arcs))
    if new == present == expected and previous.get("scene_time") == stamp:
        return Result("unchanged", "Identical meteor pair retained", overlay.count)
    state["products"]["meteor"] = dict(zip(DIGEST_KEYS, new, strict=True),
                                       scene_time=stamp, count=overlay.count)
    publisher.publish(state, None, first=overlay.markers, second=overlay.arcs, expected=expected)
    return Result("changed", "Meteor marker and arc published", overlay.count)
