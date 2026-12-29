"""A deliberately limited, non-owning swaybg overlay for Sway and Niri."""
from __future__ import annotations

import ctypes
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import stat
import struct
import subprocess
import time

from wayland_session import (CacheSession, MAX_BYTES, Refusal, RenderFailure, TOKEN,
                             command, new_file, read_regular, runtime_dir,
                             verify_png, wayland_socket)

OWNER = b"xplanet-wayland-layer-managed-v1\n"
SLOTS = ("frame-a.png", "frame-b.png")
OVERLAY_DESKTOPS = {"sway": ("SWAYSOCK", "swaymsg"),
                    "niri": ("NIRI_SOCKET", "niri")}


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


@dataclass(frozen=True)
class Output:
    name: str
    width: int
    height: int
    scale: float
    transform: str

    @classmethod
    def parse(cls, desktop: str, raw: str):
        try:
            rows = json.loads(raw)
            if desktop == "sway":
                if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                    raise ValueError
                active = [row for row in rows if row.get("active") is True]
                if len(active) != 1:
                    raise ValueError
                row = active[0]
                mode = row["current_mode"]
                width, height = mode["width"], mode["height"]
                name, scale, transform = row["name"], row["scale"], row["transform"]
            else:
                if not isinstance(rows, dict) or not all(isinstance(row, dict) for row in rows.values()):
                    raise ValueError
                active = [row for row in rows.values() if row.get("current_mode") is not None]
                if len(active) != 1:
                    raise ValueError
                row = active[0]
                index = row["current_mode"]
                if type(index) is not int or index < 0:
                    raise ValueError
                mode = row["modes"][index]
                width, height = mode["width"], mode["height"]
                name, scale, transform = row["name"], row["logical"]["scale"], row["logical"]["transform"]
            if (not isinstance(name, str) or not TOKEN.fullmatch(name)
                    or type(width) is not int or type(height) is not int
                    or not 1 <= width <= 32768 or not 1 <= height <= 32768
                    or type(scale) not in (int, float) or not 0.1 <= scale <= 8
                    or not isinstance(transform, str) or not transform):
                raise ValueError
            return cls(name, width, height, float(scale), transform)
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            raise Refusal(f"requires exactly one active {desktop} output with known geometry") from exc


class LayerBackend:
    def __init__(self, desktop):
        if desktop not in OVERLAY_DESKTOPS:
            raise Refusal("unqualified layer-shell desktop")
        self.desktop = desktop
        self.wayland = wayland_socket()
        env, binary = OVERLAY_DESKTOPS[desktop]
        self.ipc = Path(os.environ.get(env, ""))
        self.tool = shutil.which(binary)
        if not self.tool:
            raise Refusal(f"{binary} is required")
        self.swaybg = shutil.which("swaybg")
        self.identity = self.check()

    def check(self):
        try:
            if wayland_socket() != self.wayland:
                raise ValueError
            pid = peer_pid(runtime_dir() / self.wayland)
            if peer_pid(self.ipc) != pid:
                raise ValueError
            return pid
        except (OSError, ValueError) as exc:
            raise Refusal("compositor IPC does not match the live Wayland socket") from exc

    def display(self):
        if self.check() != self.identity:
            raise Refusal("compositor changed; stop this session")
        args = ("-s", str(self.ipc), "-t", "get_outputs", "-r") if self.desktop == "sway" else (
            "msg", "--json", "outputs")
        return Output.parse(self.desktop, command(self.tool, *args))

    def require_swaybg(self):
        if not self.swaybg:
            raise Refusal("swaybg is required; install the swaybg package")

    def launch(self, output, frame):
        self.require_swaybg()
        return spawn_swaybg([self.swaybg, "-o", output.name, "-i", str(frame), "-m", "fit"])


def spawn_swaybg(argv):
    """Single-threaded foreground launcher: no child can survive its parent."""
    prctl = ctypes.CDLL(None, use_errno=True).prctl
    parent = os.getpid()

    def bind_lifetime():
        # PR_SET_PDEATHSIG. Check the parent after setting the signal to
        # close the race where it dies before the registration.
        if prctl(1, signal.SIGKILL, 0, 0, 0) != 0 or os.getppid() != parent:
            os._exit(127)

    return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, preexec_fn=bind_lifetime,
                            close_fds=True)


def stop_child(child):
    if child is None:
        return
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=2)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=2)
    else:
        child.wait()


class LayerSession(CacheSession):
    def __init__(self, backend, cache, fd):
        super().__init__(backend, cache, fd, label=backend.desktop)
        self.child = None

    def open(self):
        self.backend.require_swaybg()
        output = self.backend.display()
        # The overlay never changes another program's configuration, and
        # death of the parent drops every owned surface. Only our private
        # bounded frame slots may remain after an abrupt exit.
        self.restore()
        return output

    def publish(self, original, current, data):
        if self.backend.display() != original:
            raise Refusal("display changed; stopping overlay")
        if current and self.child.poll() is None:
            if read_regular(current, MAX_BYTES, dir_fd=self.fd, verify_private=True) == data:
                return current
        verify_png(data)
        next_slot = SLOTS[1] if current == SLOTS[0] else SLOTS[0]
        self.remove(next_slot)
        new_file(self.fd, next_slot, data)
        os.fsync(self.fd)
        if self.backend.display() != original:
            raise Refusal("display changed before overlay handoff")
        try:
            candidate = self.backend.launch(original, self.cache / next_slot)
        except (OSError, subprocess.SubprocessError) as exc:
            raise RenderFailure("swaybg could not start") from exc
        try:
            try:
                status = candidate.wait(timeout=1)
            except subprocess.TimeoutExpired:
                status = None
            if status is not None or candidate.poll() is not None:
                raise RenderFailure("replacement swaybg exited before handoff")
            if self.backend.display() != original:
                raise Refusal("display changed during overlay handoff")
            # Liveness is not a presentation acknowledgment. Ordering of
            # same-layer surfaces is compositor-specific and must be qualified
            # visually, not inferred from the successful wait above.
            stop_child(self.child)
            self.child = candidate
        except BaseException:
            stop_child(candidate)
            raise
        return next_slot

    def restore(self):
        stop_child(self.child)
        self.child = None
        for slot in SLOTS:
            self.remove(slot)
        os.fsync(self.fd)
        return True
