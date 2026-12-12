"""Draft meteor publication. No registration in TotalMarker's live controls."""
from dataclasses import dataclass
import hashlib
from types import SimpleNamespace

from ..errors import FeedError, StorageError
from ..meteor_model import load_catalog, render, utc
from ..state import PairPublisher, load_state

MARKER = "markers/meteor"
ARC = "arcs/meteor"
LOCK = ".state/totalmarker/meteor-draft.lock"
STATE = ".state/totalmarker/meteor-draft.json"
JOURNAL = ".state/totalmarker/meteor-draft.pending.json"
UNUSED_LABEL = ".state/totalmarker/meteor-draft.unused-label"
DIGEST_KEYS = ("marker_sha256", "arc_sha256")


@dataclass(frozen=True)
class Result:
    outcome: str
    message: str
    count: int = 0


def _sha(raw):
    return None if raw is None else hashlib.sha256(raw).hexdigest()


def refresh(fs, *, enabled, scene_time, catalog_reader=load_catalog):
    """Publish, recover, or withdraw a pair in a caller-owned scratch root.

    This draft has its own lock and state. The production integration must use
    TotalMarker's shared lock/recovery and the renderer's scene clock.
    """
    if type(enabled) is not bool:
        raise FeedError("Meteor enabled must be a boolean")
    stamp = utc(scene_time).isoformat() if enabled else None
    settings = SimpleNamespace(state=STATE, labels=UNUSED_LABEL,
                               meteor=SimpleNamespace(journal=JOURNAL))
    for path in (MARKER, ARC, LOCK, STATE, JOURNAL, UNUSED_LABEL):
        fs.resolve(path, write=True, follow_symlinks=False)
    publisher = PairPublisher(fs, settings, "meteor", MARKER, ARC, *DIGEST_KEYS,
                              verify_ownership=True)
    with fs.lock(LOCK):
        publisher.recover()
        state = load_state(fs, STATE)
        previous = state["products"].get("meteor", {})
        if not isinstance(previous, dict):
            raise StorageError("Invalid saved meteor draft state")
        expected = tuple(previous.get(key) for key in DIGEST_KEYS)
        present = tuple(_sha(fs.read(path, publisher.LIMIT, follow_symlinks=False))
                        if fs.file_stat(path) else None for path in (MARKER, ARC))
        if any(actual not in (None, wanted) for actual, wanted in zip(present, expected, strict=True)):
            raise StorageError("Refusing to replace or remove an unverified meteor draft output")

        def withdraw():
            # An empty result is absence, never comment-only placeholders.
            if expected != (None, None):
                state["products"].pop("meteor", None)
                publisher.publish(state, None, remove=True, expected=expected)
            return "removed" if any(present) else "unchanged"

        if not enabled:
            return Result(withdraw(), "Meteor overlay disabled")
        try:
            overlay = render(catalog_reader(), scene_time)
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
