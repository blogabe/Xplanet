"""Read saved TotalMarker state safely. No provider calls, locks or journal replay."""

import json
import os
import stat

from totalmarker.errors import TotalMarkerError
from totalmarker.state import STATE_LIMIT, validate_state

OUTCOMES = (None, "installed", "updated", "unchanged", "cached", "failed")


class CaptureError(ValueError):
    pass


class CaptureRace(CaptureError):
    pass


def json_bytes(value):
    return (json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def read_stable(fs, path, limit):
    """Descriptor-held bounded regular read; no create, lock or recovery paths."""
    try:
        with fs.parent(path) as (parent, name):
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            with os.fdopen(fd, "rb") as source:
                before = os.fstat(source.fileno())
                if not stat.S_ISREG(before.st_mode) or before.st_size > limit:
                    raise CaptureError(
                        "A required saved product input is not a bounded regular file."
                    )
                raw = source.read(limit + 1)
                after = os.fstat(source.fileno())
                named = os.stat(name, dir_fd=parent, follow_symlinks=False)
                key = lambda item: (
                    item.st_dev,
                    item.st_ino,
                    item.st_size,
                    item.st_mtime_ns,
                    item.st_ctime_ns,
                )
                if key(before) != key(after) or key(before) != key(named):
                    raise CaptureRace(
                        "Saved product inputs changed during capture; retry when publication finishes."
                    )
                if len(raw) > limit:
                    raise CaptureError("A required saved product input exceeds its size limit.")
                return raw
    except (FileNotFoundError, TotalMarkerError, OSError):
        raise CaptureError(
            "A required saved product input is missing, unreadable or outside the selected root."
        ) from None


def read_state(fs, path):
    try:
        return validate_state(json.loads(read_stable(fs, path, STATE_LIMIT)))
    except (TotalMarkerError, ValueError, UnicodeError, RecursionError) as exc:
        if isinstance(exc, CaptureError):
            raise
        raise CaptureError(
            "Saved TotalMarker state cannot be validated; preserve it for normal recovery."
        ) from None


def publication_pending(fs, settings):
    # All product journals carry shared state; inspect presence, never contents.
    journals = [settings.journal] + [
        getattr(settings, name).journal
        for name in ("quake", "storm", "volcano", "norad", "eclipse", "santa")
    ]
    return any(fs.file_stat(path) is not None for path in dict.fromkeys(journals))
