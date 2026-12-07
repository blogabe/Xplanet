"""Find editable TOML scenes already saved in the checkout's config directory."""

from contextlib import contextmanager
import os
from pathlib import Path
import tomllib

from .declarative import read_scene_source
from .fileio import same_directory

MAX_ENTRIES = 512
MAX_CANDIDATES = 96
EXCLUDED = {"configurator-start.scene.toml", "launcher.toml", "totalmarker.toml"}


def _candidate(name):
    lower = name.lower()
    return (
        Path(name).name == name
        and all(c.isprintable() for c in name)
        and "\\" not in name
        and lower.endswith(".toml")
        and not name.startswith(".")
        and not lower.endswith(".example.toml")
        and lower not in EXCLUDED
    )


def _looks_like_scene(name, text):
    try:
        doc = tomllib.loads(text)
    except (ValueError, RecursionError):
        # A deliberately named scene can be a work in progress. Validation
        # stays in the editor; never open assets just to populate the picker.
        return name.lower().endswith(".scene.toml")
    if type(doc.get("schema_version")) is not int:
        return False
    return (
        "target" in doc
        or "camera" in doc
        or {"maps", "output"} <= doc.keys()
        or {"clock", "output"} <= doc.keys()
    )


@contextmanager
def _config_directory(root):
    config = Path(root).resolve(strict=True) / "config"
    fd = os.open(config, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        same_directory(config, fd)
        yield config, fd
        same_directory(config, fd)
    finally:
        os.close(fd)


def list_saved_scenes(root):
    """List names only; never open scene assets or consult the renderer."""
    with _config_directory(root) as (_, fd):
        candidates = []
        with os.scandir(fd) as entries:
            for number, entry in enumerate(entries, 1):
                if number > MAX_ENTRIES:
                    raise ValueError("Too many config entries. Open a scene with config --scene.")
                if not _candidate(entry.name) or not entry.is_file(follow_symlinks=False):
                    continue
                candidates.append(entry.name)
                if len(candidates) > MAX_CANDIDATES:
                    raise ValueError("Too many TOML files. Open a scene with config --scene.")
        result = []
        for name in candidates:
            try:
                text = read_scene_source(name, dir_fd=fd)
            except (OSError, ValueError):
                continue
            if _looks_like_scene(name, text):
                result.append(name)
    return sorted(result, key=lambda name: (name.casefold(), name))


def open_saved_scene(root, name):
    """Recheck a selection because its file may have changed since listing."""
    if not _candidate(name):
        raise ValueError("Choose a saved TOML scene.")
    with _config_directory(root) as (config, fd):
        text = read_scene_source(name, dir_fd=fd)
        if not _looks_like_scene(name, text):
            raise ValueError("This file is no longer a saved TOML scene.")
    return config / name, text
