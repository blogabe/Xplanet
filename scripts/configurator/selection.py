"""Shared path, read and state-directory checks for scene review and selection."""

from pathlib import Path
import hashlib, os, stat
from .fileio import fingerprint
from .workspace import read_bounded


def digest(data):
    return hashlib.sha256(data).hexdigest()


def real_path(path):
    value = Path(path).expanduser()
    if (
        not value.is_absolute()
        or any(not c.isprintable() for c in str(value))
        or value.parent != value.parent.resolve()
    ):
        raise ValueError("Use an absolute path without controls or symlink ancestors.")
    return value


def read_file(path, limit):
    path = real_path(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError("Expected a bounded regular scene file: " + str(path))
        raw = read_bounded(fd, limit)
        if len(raw) > limit or any(
            fingerprint(value) != fingerprint(info)
            for value in (os.fstat(fd), os.stat(path, follow_symlinks=False))
        ):
            raise ValueError("Scene file changed during reading.")
        return raw, fingerprint(info)
    finally:
        os.close(fd)


class UncertainSelection(RuntimeError):
    pass


def prepare_state(root):
    root = real_path(root)
    if root != root.resolve() or not root.is_dir():
        raise ValueError("Project root must be a real directory.")
    if not (root / "config").is_dir() or (root / "config").is_symlink():
        raise ValueError("A real project config directory is required.")
    for name in (".state", ".state/xplanet"):
        path = real_path(root / name)
        created = False
        try:
            path.mkdir(mode=0o700)
            created = True
        except FileExistsError:
            pass
        if path.is_symlink() or not path.is_dir():
            raise ValueError("Scene state must use real directories.")
        if created:
            parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(parent)
            finally:
                os.close(parent)
