#!/usr/bin/python3
"""Explicit, file-backed Xplanet presenter for GNOME Shell on Wayland."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import os
import re
import stat
import struct
import sys
import zlib
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote, urlsplit

SCHEMA = "org.gnome.desktop.background"
KEYS = ("picture-uri", "picture-uri-dark")
OWNER = b"xplanet-gnome-wallpaper-v1\n"
from wayland_session import (MAX_BYTES, FRAME_NAME, Refusal, new_file, private,
                             read_regular, verify_png, cache_locked as _cache_locked)


def cache_locked(path, *, owner=OWNER):
    return _cache_locked(path, owner=owner)


def keep_name(uri, cache):
    # Resolve percent escapes and aliases to the private cache where possible.
    parts = urlsplit(uri)
    if parts.scheme != "file" or parts.netloc not in ("", "localhost"):
        return None
    path = Path(unquote(parts.path)).resolve()
    return path.name if path.parent == cache and FRAME_NAME.fullmatch(path.name) else None


def prune(dir_fd, keep):
    for name in os.listdir(dir_fd):
        if (FRAME_NAME.fullmatch(name) and name not in keep) or name == ".pending":
            st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
            if not private(st, stat.S_ISREG) or st.st_nlink != 1:
                raise Refusal(f"unexpected cache member: {name}")
            os.unlink(name, dir_fd=dir_fd)


def publish(source: Path, cache: Path, settings) -> str:
    data = read_regular(source, MAX_BYTES)
    verify_png(data)
    digest = hashlib.sha256(data).hexdigest()
    name = f"frame-{digest}.png"
    desired = (cache / name).as_uri()
    with cache_locked(cache) as dir_fd:
        before = settings.read()
        keep = {keep_name(uri, cache) for uri in before}
        # Only private app-owned media not referenced by the live desktop keys
        # is pruned. Files from the previous transition survive one full pass.
        prune(dir_fd, keep | {name})
        try:
            existing = read_regular(name, MAX_BYTES, dir_fd=dir_fd, verify_private=True)
        except FileNotFoundError:
            new_file(dir_fd, ".pending", data)
            # Serialized, app-owned directory; replace only a reserved temp name.
            os.rename(".pending", name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        else:
            if hashlib.sha256(existing).hexdigest() != digest:
                raise Refusal("managed frame bytes do not match their immutable name")
        os.fsync(dir_fd)
        if before != (desired, desired):
            # The desktop may have changed between earlier inspection and the
            # file write. Do not overwrite a newly selected external image.
            if settings.read() != before:
                raise Refusal("desktop selection changed while preparing the frame")
            settings.set_both(desired)
        # On failure retain old and new files. The next call consults the
        # backend's actual references before pruning anything. Verify this
        # even when the candidate originally matched both active settings.
        if settings.read() != (desired, desired):
            raise Refusal("GNOME did not confirm both wallpaper settings")
    return digest


class GnomeSettings:
    def __init__(self):
        from gi.repository import Gio

        self.gio = Gio
        sources = Gio.SettingsSchemaSource.get_default()
        self.schema = sources.lookup(SCHEMA, True) if sources is not None else None
        if self.schema is None or not all(self.schema.has_key(key) for key in KEYS):
            raise Refusal("GNOME light and dark wallpaper settings are unavailable")

    def settings(self):
        return self.gio.Settings.new_full(self.schema, None, None)

    def read(self):
        obj = self.settings()
        return tuple(obj.get_string(key) for key in KEYS)

    def set_both(self, uri):
        obj = self.settings()
        if not all(obj.is_writable(key) for key in KEYS):
            raise Refusal("at least one GNOME wallpaper setting is locked")
        obj.delay()
        if not all(obj.set_string(key, uri) for key in KEYS):
            obj.revert()
            raise Refusal("could not stage both GNOME wallpaper settings")
        obj.apply()
        self.gio.Settings.sync()


def require_session():
    desktops = os.environ.get("XDG_CURRENT_DESKTOP", "").casefold().split(":")
    if (
        sys.platform != "linux" or os.geteuid() == 0 or "gnome" not in desktops
        or os.environ.get("XDG_SESSION_TYPE") != "wayland"
        or not os.environ.get("DBUS_SESSION_BUS_ADDRESS")
        or os.environ.get("GSETTINGS_BACKEND", "dconf") != "dconf"
    ):
        raise Refusal("this presenter requires the logged-in GNOME Wayland session")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-frame", type=Path)
    parser.add_argument("--apply", type=Path)
    parser.add_argument("--cache", type=Path)
    options = parser.parse_args()
    try:
        if options.check_frame is not None and options.apply is None and options.cache is None:
            frame = read_regular(options.check_frame, MAX_BYTES)
            verify_png(frame)
            print(hashlib.sha256(frame).hexdigest())
        elif options.apply is not None and options.cache is not None and options.check_frame is None:
            require_session()
            print(publish(options.apply, options.cache, GnomeSettings()))
        else:
            parser.error("use --check-frame PNG or --apply PNG --cache /absolute/private/path")
    except (ImportError, OSError, ValueError, RuntimeError, Refusal) as error:
        print(f"xplanet-gnome-wallpaper: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
