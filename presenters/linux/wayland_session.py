#!/usr/bin/env python3
"""Shared, bounded foreground wallpaper session machinery for Linux Wayland."""
from __future__ import annotations

import argparse
from datetime import UTC, datetime
import fcntl
import json
import os
from pathlib import Path
import re
import resource
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from typing import Callable
import zlib

MAX_BYTES = 64 * 1024 * 1024
MAX_PIXELS = 24_000_000
NOFOLLOW = os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
TOKEN = re.compile(r"[A-Za-z0-9._-]{1,128}\Z")
FRAME_NAME = re.compile(r"frame-[0-9a-f]{64}\.png\Z")
RECEIPT = "restore.json"
DRAFT = ".restore-new"
SCRATCH = ".render.png"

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
def cache_locked(path, *, owner):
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



class RenderFailure(Exception):
    pass


class CacheSession:
    def __init__(self, backend, cache: Path, fd: int, *, label: str):
        self.label = label
        self.backend, self.cache, self.fd = backend, cache, fd

    def remove(self, name: str) -> None:
        try:
            st = os.stat(name, dir_fd=self.fd, follow_symlinks=False)
        except FileNotFoundError:
            return
        if not private(st, stat.S_ISREG) or st.st_nlink != 1:
            raise Refusal(f"unsafe file in the {self.label} cache: {name}")
        os.unlink(name, dir_fd=self.fd)

    def write_receipt(self, body: dict) -> None:
        self.remove(DRAFT)
        new_file(self.fd, DRAFT, json.dumps(body).encode("utf-8"))
        os.replace(DRAFT, RECEIPT, src_dir_fd=self.fd, dst_dir_fd=self.fd)
        os.fsync(self.fd)

def limit_render_size() -> None:
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_BYTES, MAX_BYTES))


def render(args: argparse.Namespace, session: CacheSession) -> bytes:
    session.remove(SCRATCH)
    frame = session.cache / SCRATCH
    try:
        argv = ["--scene", str(args.scene), "--project-root",
                str(args.project_root), "--output", str(frame)]
        opts = dict(check=True, timeout=90, stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, preexec_fn=limit_render_size, umask=0o077)
        launcher = os.environ.get("XPLANET_SANTA_ROOT")
        if launcher:
            from totalmarker.santa_wallpaper import run
            run(argv, args.renderer, Path(launcher), datetime.now(UTC), **opts)
        else:
            subprocess.run([str(args.renderer), *argv], **opts)
        data = read_regular(SCRATCH, MAX_BYTES, dir_fd=session.fd, verify_private=True)
        verify_png(data)
        return data
    except (OSError, subprocess.SubprocessError, Refusal) as exc:
        raise RenderFailure("renderer did not produce a valid complete PNG") from exc
    finally:
        session.remove(SCRATCH)


def log_identity(args: argparse.Namespace) -> None:
    """One bounded, optional startup probe; never touch an installed session."""
    root = Path(__file__).resolve().parents[2]
    script = root / "scripts/lib/xplanet/session-identity.sh"
    fallback = (
        "Xplanet desktop session: launcher_commit=unknown "
        "renderer_version=unknown renderer_commit=unknown"
    )

    def limit_version_output():
        resource.setrlimit(resource.RLIMIT_FSIZE, (8192, 8192))

    report = ""
    try:
        renderer = args.renderer.resolve(strict=True)
        with tempfile.TemporaryDirectory(prefix="xplanet-wayland-version-") as folder:
            with tempfile.TemporaryFile(dir=folder) as output:
                result = subprocess.run(
                    [str(renderer), "-version"], stdin=subprocess.DEVNULL,
                    stdout=output, stderr=subprocess.DEVNULL, timeout=3,
                    cwd=folder, env={**os.environ, "HOME": folder, "TMPDIR": folder,
                                     "XDG_CACHE_HOME": folder, "LC_ALL": "C"},
                    preexec_fn=limit_version_output,
                )
                if result.returncode == 0:
                    output.seek(0)
                    report = output.read(8192).decode("utf-8", "replace").replace("\x00", "")
        result = subprocess.run(
            ["/bin/sh", str(script), str(root), str(renderer), report],
            stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=False,
        )
        if result.returncode == 0:
            return
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        pass
    print(fallback, flush=True)


def run(args: argparse.Namespace, session: CacheSession, stopped: Callable[[], bool]) -> None:
    original = session.open()
    log_identity(args)
    current = None
    try:
        while not stopped():
            try:
                frame = render(args, session)
                if not stopped():
                    current = session.publish(original, current, frame)
                    print(f"Xplanet {session.label}: frame ready ({current})", flush=True)
            except RenderFailure as exc:
                detail = f": {exc}" if str(exc) else ""
                if current is None:
                    raise Refusal(f"initial render failed; wallpaper was not changed{detail}") from exc
                print(f"Xplanet {session.label}: render failed; retaining last good frame{detail}", file=sys.stderr, flush=True)
            deadline = time.monotonic() + args.interval
            while not stopped():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(remaining, 0.25))
    finally:
        session.restore()


def absolute(value: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        raise argparse.ArgumentTypeError("expected an absolute path")
    return path


def interval(value: str) -> int:
    seconds = int(value)
    if not 1 <= seconds <= 86400:
        raise argparse.ArgumentTypeError("expected 1–86400 seconds")
    return seconds


def runtime_dir() -> Path:
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", ""))
    if not runtime.is_absolute() or runtime.resolve() != runtime:
        raise Refusal("expected a canonical private Wayland runtime directory")
    info = runtime.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise Refusal("unsafe Wayland runtime directory")
    return runtime



def wayland_socket() -> str:
    name = os.environ.get("WAYLAND_DISPLAY", "")
    if (sys.platform != "linux" or os.geteuid() == 0
            or os.environ.get("XDG_SESSION_TYPE") != "wayland"
            or not TOKEN.fullmatch(name)):
        raise Refusal("requires a local non-root Wayland session (XDG_SESSION_TYPE=wayland; for console-launched Sway set XDG_CURRENT_DESKTOP=sway in the real session)")
    info = (runtime_dir() / name).lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
        raise Refusal("unsafe Wayland socket")
    return name


@contextmanager
def session_lock(identity: str):
    if not TOKEN.fullmatch(identity):
        raise Refusal("invalid Wayland session identity")
    path = runtime_dir() / f"xplanet-wayland-{identity}.lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT | NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if not private(info, stat.S_ISREG) or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1:
            raise Refusal("unsafe Xplanet Wayland session lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Refusal("another Xplanet session owns this desktop or settings backend") from exc
        yield
    finally:
        os.close(fd)


def command(*argv: str, error="wallpaper owner did not return a usable reply") -> str:
    try:
        result = subprocess.run(list(argv), check=True, capture_output=True, timeout=5,
                                text=True, stdin=subprocess.DEVNULL)
    except (OSError, UnicodeError, subprocess.SubprocessError) as exc:
        raise Refusal(error) from exc
    if len(result.stdout) > 65536:
        raise Refusal("wallpaper owner returned an oversized reply")
    return result.stdout.rstrip("\r\n")


def foreground(args, session):
    stopped = False

    def stop_requested(_signo, _frame):
        nonlocal stopped
        stopped = True

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, stop_requested)
    run(args, session, lambda: stopped)

def peer_pid(path: Path) -> int:
    """Bind the IPC connection to the same compositor as the Wayland socket."""
    if not path.is_absolute() or path.resolve() != path or not path.is_relative_to(runtime_dir()):
        raise Refusal("expected a local compositor socket")
    info = path.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
        raise Refusal("unsafe compositor socket")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(2)
        conn.connect(str(path))
        pid, uid, _gid = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    if uid != os.getuid() or pid <= 1:
        raise Refusal("could not identify the local compositor")
    return pid
