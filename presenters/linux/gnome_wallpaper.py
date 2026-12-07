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
FRAME_NAME = re.compile(r"frame-[0-9a-f]{64}\.png\Z")
MAX_BYTES = 64 * 1024 * 1024
MAX_PIXELS = 24_000_000
NOFOLLOW = os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK


class Refusal(Exception):
    pass


def private(st, mode):
    return mode(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077


def read_regular(path, limit, *, dir_fd=None, verify_private=False):
    fd = os.open(path, os.O_RDONLY | NOFOLLOW, dir_fd=dir_fd)
    with os.fdopen(fd, "rb") as file:
        st = os.fstat(file.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
            raise Refusal("expected a bounded regular file")
        if verify_private and (not private(st, stat.S_ISREG) or st.st_nlink != 1):
            raise Refusal(f"unsafe file in the private cache: {path}")
        data = file.read(limit + 1)
        if len(data) > limit:
            raise Refusal("file exceeds byte limit")
        return data


def verify_png(data):
    """Validate every row of the renderer's bounded noninterlaced RGB(A) PNG."""
    if not data.startswith(b"\x89PNG\r\n\x1a\n") or len(data) < 45:
        raise Refusal("expected a complete PNG frame")
    view = memoryview(data)
    pos, chunks, saw_data, saw_end = 8, 0, False, False
    ancillary = {b"sRGB": 1, b"gAMA": 4, b"cHRM": 32, b"pHYs": 9}
    seen = set()
    inflater = zlib.decompressobj()
    expected = decoded = stride = 0

    def inflate(block):
        nonlocal decoded
        while True:
            if block and inflater.eof:
                raise Refusal("extra compressed PNG data")
            limit = min(256 * 1024, expected - decoded + 1)
            try:
                output = inflater.decompress(block, limit)
            except zlib.error as error:
                raise Refusal("PNG pixel decoding failed") from error
            offset = (-decoded) % stride
            if (
                inflater.unused_data or decoded + len(output) > expected
                or any(value > 4 for value in output[offset::stride])
            ):
                raise Refusal("invalid PNG pixel stream")
            decoded += len(output)
            block = inflater.unconsumed_tail
            if not block and (len(output) < limit or inflater.eof):
                break

    while pos + 12 <= len(view) and chunks < 100_000:
        length, name = struct.unpack_from(">I4s", view, pos)
        end = pos + length + 12
        if end > len(view):
            raise Refusal("truncated PNG chunk")
        if zlib.crc32(view[pos + 4 : end - 4]) != struct.unpack_from(">I", view, end - 4)[0]:
            raise Refusal("PNG checksum mismatch")
        if chunks == 0:
            if name != b"IHDR" or length != 13:
                raise Refusal("missing PNG header")
            w, h, depth, color, comp, filt, interlace = struct.unpack_from(">IIBBBBB", view, pos + 8)
            if (
                not 0 < w <= 32768 or not 0 < h <= 32768 or w * h > MAX_PIXELS
                or depth != 8 or color not in (2, 6) or (comp, filt, interlace) != (0, 0, 0)
            ):
                raise Refusal("unsupported PNG frame dimensions or format")
            stride = 1 + w * (3 if color == 2 else 4)
            expected = stride * h
        elif name == b"IDAT":
            saw_data = True
            for start in range(pos + 8, end - 4, 256 * 1024):
                inflate(view[start : min(start + 256 * 1024, end - 4)])
        elif name == b"IEND":
            saw_end = saw_data and not length and end == len(view)
            break
        elif name not in ancillary or length != ancillary[name] or saw_data or name in seen:
            raise Refusal("unexpected PNG frame chunk")
        seen.add(name)
        pos, chunks = end, chunks + 1
    if not saw_end:
        raise Refusal("missing final PNG chunk or extra trailing data")
    if not inflater.eof:
        inflate(b"")
    if not inflater.eof or decoded != expected:
        raise Refusal("incomplete PNG pixel stream")


def new_file(dir_fd, name, data):
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | NOFOLLOW, 0o600, dir_fd=dir_fd)
    with os.fdopen(fd, "wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())


@contextmanager
def cache_locked(path, *, owner=OWNER):
    if not path.is_absolute() or path.resolve() != path:
        raise Refusal("cache must be an absolute canonical path")
    parent = path.parent.stat()
    if parent.st_uid != os.getuid() or parent.st_mode & 0o022:
        raise Refusal("cache parent must be user-owned and not writable by others")
    try:
        path.mkdir(mode=0o700)
        created = True
    except FileExistsError:
        created = False
    dir_fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | NOFOLLOW)
    try:
        if not private(os.fstat(dir_fd), stat.S_ISDIR):
            raise Refusal("cache directory must be private and user-owned")
        if created:
            new_file(dir_fd, ".xplanet-cache", owner)
            os.fsync(dir_fd)
        try:
            owned = read_regular(".xplanet-cache", len(owner), dir_fd=dir_fd, verify_private=True)
        except FileNotFoundError as error:
            raise Refusal("not an Xplanet cache; choose a new path") from error
        if owned != owner:
            raise Refusal("unrecognized Xplanet cache format")
        lock = os.open(".lock", os.O_RDWR | os.O_CREAT | NOFOLLOW, 0o600, dir_fd=dir_fd)
        try:
            st = os.fstat(lock)
            if not private(st, stat.S_ISREG) or st.st_nlink != 1:
                raise Refusal("unsafe cache lock")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise Refusal("another presenter invocation holds the cache lock") from error
            yield dir_fd
        finally:
            os.close(lock)
    finally:
        os.close(dir_fd)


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
