#!/usr/bin/env python3
"""Read and guard changes to a single Plasma Wayland picture desktop."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, asdict
from urllib.parse import unquote, urlsplit

from wayland_session import (CacheSession, MAX_BYTES, RECEIPT, Refusal, new_file,
                             command, peer_pid, read_regular, runtime_dir, wayland_socket)

PICTURE = "org.kde.image"
ACTIVITY = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z")
ADDRESS = [
    "org.kde.plasmashell", "/PlasmaShell", "org.kde.PlasmaShell.evaluateScript"
]
READ = """
if (screenCount !== 1) throw Error("expected one attached screen");
var activity = currentActivity();
var d = desktopForScreen(0);
if (!d || d.screen !== 0) throw Error("desktop is not attached");
var plugin = d.wallpaperPlugin;
d.currentConfigGroup = ["Wallpaper", "org.kde.image", "General"];
var state = {activity:activity, desktop:d.id, plugin:plugin,
             image:d.readConfig("Image","")};
"""
PRINT = 'print(JSON.stringify(state));'


@dataclass(frozen=True)
class Picture:
    activity: str
    desktop: int
    plugin: str
    image: str

    @classmethod
    def parse(cls, raw: str) -> Picture:
        try:
            value = json.loads(raw)
            result = cls(**value)
        except (TypeError, ValueError) as exc:
            raise Refusal("invalid Plasma wallpaper reply") from exc
        if (
            not isinstance(result.activity, str)
            or not ACTIVITY.fullmatch(result.activity)
            or type(result.desktop) is not int
            or result.desktop < 1
            or not isinstance(result.plugin, str)
            or not isinstance(result.image, str)
        ):
            raise Refusal("invalid Plasma wallpaper identity")
        return result


def session_command() -> str:
    if (
        sys.platform != "linux"
        or os.geteuid() == 0
        or os.environ.get("XDG_SESSION_TYPE") != "wayland"
        or not os.environ.get("WAYLAND_DISPLAY")
        or not os.environ.get("DBUS_SESSION_BUS_ADDRESS")
    ):
        raise Refusal("requires the local non-root Plasma Wayland session")
    qdbus = shutil.which("qdbus6")
    if not qdbus:
        debian = Path("/usr/lib/qt6/bin/qdbus")
        if debian.is_file() and os.access(debian, os.X_OK):
            qdbus = str(debian)
    if not qdbus:
        raise Refusal("Qt 6 qdbus is required")
    return qdbus


class Plasma:
    def __init__(self, qdbus: str, wayland: str | None = None):
        self.qdbus, self.wayland = qdbus, wayland

    def guard(self):
        if self.wayland is None:
            return  # Stand-in backend tests only; the public route binds a socket.
        if wayland_socket() != self.wayland:
            raise Refusal("Plasma Wayland session changed")
        def pid(name):
            result = self.call(["org.freedesktop.DBus", "/org/freedesktop/DBus",
                                "org.freedesktop.DBus.GetConnectionUnixProcessID", name])
            try:
                return int(result.strip())
            except ValueError as exc:
                raise Refusal("invalid Plasma service process identity") from exc
        # Plasma 6 normally inherits its listening socket from KWinWrapper.
        # Direct KWin is also possible; never trust an unrelated session bus.
        peer = peer_pid(runtime_dir() / self.wayland)
        if peer != pid("org.kde.KWin") and peer != pid("org.kde.KWinWrapper"):
            raise Refusal("Plasma service does not match the live Wayland socket")
        shell = pid("org.kde.plasmashell")
        if shell <= 1:
            raise Refusal("invalid Plasma shell process")
        with open(f"/proc/{shell}/environ", "rb") as stream:
            entries = stream.read(1024 * 1024 + 1).split(b"\0")
        if f"WAYLAND_DISPLAY={self.wayland}".encode() not in entries:
            raise Refusal("Plasma shell belongs to another display")

    def geometry(self):
        self.guard()
        raw = self.call([*ADDRESS, READ + 'var r=screenGeometry(0); print(JSON.stringify([r.x,r.y,r.width,r.height]));'])
        try:
            values = json.loads(raw)
            if (not isinstance(values, list) or len(values) != 4
                    or not all(type(v) in (int, float) for v in values)
                    or not 1 <= values[2] <= 32768 or not 1 <= values[3] <= 32768):
                raise ValueError
            return values
        except ValueError as exc:
            raise Refusal("could not verify Plasma screen geometry") from exc

    def call(self, args: list[str]) -> str:
        return command(self.qdbus, *args, error="could not verify wallpaper state through Plasma D-Bus")

    def evaluate(self, script: str) -> Picture:
        return Picture.parse(self.call([*ADDRESS, script]))

    def read(self) -> Picture:
        self.guard()
        return self.evaluate(READ + PRINT)

    def live_image(self) -> str:
        self.guard()
        result = self.call([*ADDRESS[:2], "org.kde.PlasmaShell.wallpaper", "0"])
        images = re.findall(r"^Image:[ \t]*(.*)$", result, re.MULTILINE)
        if len(images) != 1:
            raise Refusal("Plasma did not report exactly one live wallpaper image")
        return images[0]

    def replace(self, expected: Picture, candidate: Path) -> Picture:
        """Change just Image, and refuse a changed activity, desktop or picture."""
        if expected.plugin != PICTURE:
            raise Refusal("requires the static picture plugin")
        if not candidate.is_absolute() or not candidate.is_file():
            raise Refusal("wallpaper candidate must be an existing absolute file")
        return self._write(expected, candidate.as_uri())

    def restore(self, expected: Picture, original: Picture) -> Picture:
        if (original.activity, original.desktop, original.plugin) != (
            expected.activity, expected.desktop, PICTURE
        ) or expected.plugin != PICTURE:
            raise Refusal("wallpaper restore target changed")
        self.check_original(original)
        return self._write(expected, original.image)

    @staticmethod
    def check_original(original: Picture) -> None:
        if original.image:
            try:
                url = urlsplit(original.image)
                path = Path(unquote(url.path, errors="strict"))
                if (url.scheme != "file" or url.netloc or url.query or url.fragment
                        or not path.is_absolute() or not path.is_file()):
                    raise ValueError
            except (OSError, ValueError) as exc:
                raise Refusal("original wallpaper is not an available local file") from exc

    def _write(self, expected: Picture, uri: str) -> Picture:
        self.guard()
        if self.live_image() != expected.image:
            raise Refusal("live wallpaper differs from its stored value")
        original = json.dumps(expected.image)
        script = READ + f"""
if (state.activity !== {json.dumps(expected.activity)} ||
    state.desktop !== {expected.desktop} || state.plugin !== "{PICTURE}" ||
    state.image !== {original}) throw Error("wallpaper changed before apply");
d.writeConfig("Image", {json.dumps(uri)});
state.image = d.readConfig("Image", "");
""" + PRINT
        wanted = Picture(expected.activity, expected.desktop, PICTURE, uri)
        if (self.evaluate(script) != wanted or self.read() != wanted
                or self.live_image() != wanted.image):
            raise Refusal("Plasma did not confirm the requested wallpaper")
        return wanted


OWNER = b"xplanet-plasma-managed-v1\n"
TARGET = "target.json"
SLOTS = ("frame-a.png", "frame-b.png")


class PlasmaSession(CacheSession):
    def __init__(self, backend: Plasma, cache: Path, fd: int, *, label="Plasma"):
        super().__init__(backend, cache, fd, label=label)
        self.slots = {name: (cache / name).as_uri() for name in SLOTS}

    def save(self, original: Picture, current: str | None, pending: str | None) -> None:
        self.write_receipt(dict(original=asdict(original), current=current, pending=pending))

    def receipt(self) -> tuple[Picture, str | None, str | None] | None:
        try:
            raw = read_regular(RECEIPT, 16384, dir_fd=self.fd, verify_private=True)
        except FileNotFoundError:
            return None
        try:
            state = json.loads(raw)
            if set(state) != {"original", "current", "pending"}:
                raise ValueError
            original = Picture.parse(json.dumps(state["original"]))
            current, pending = state["current"], state["pending"]
            if (original.plugin != PICTURE or original.image in self.slots.values()
                    or current not in (None, *SLOTS) or pending not in (None, *SLOTS)
                    or (current is not None and current == pending)):
                raise ValueError
            return original, current, pending
        except (TypeError, ValueError) as exc:
            raise Refusal(f"invalid {self.label} restore receipt") from exc

    def state(self, original: Picture, slot: str | None) -> Picture:
        return Picture(original.activity, original.desktop, original.plugin,
                       self.slots[slot] if slot is not None else original.image)

    def open(self) -> Picture:
        if self.receipt() is not None:
            raise Refusal("a prior session needs explicit restore; use desktop-wayland restore --cache with this same cache")
        original = self.backend.read()
        if original.plugin != PICTURE or original.image in self.slots.values():
            raise Refusal("the active wallpaper is not an unmanaged static picture")
        if self.backend.live_image() != original.image:
            raise Refusal("live and stored wallpapers disagree")
        self.backend.check_original(original)
        target = json.dumps([original.activity, original.desktop]).encode("utf-8")
        try:
            binding = read_regular(TARGET, 256, dir_fd=self.fd, verify_private=True)
        except FileNotFoundError:
            new_file(self.fd, TARGET, target)
            os.fsync(self.fd)
        else:
            if binding != target:
                raise Refusal(f"this cache belongs to another {self.label} activity or desktop")
        return original

    def publish(self, original: Picture, current: str | None, data: bytes) -> str:
        expected = self.state(original, current)
        if self.backend.read() != expected or self.backend.live_image() != expected.image:
            raise Refusal("desktop selection changed; wallpaper ownership was not taken")
        if current is not None:
            old = read_regular(current, MAX_BYTES, dir_fd=self.fd, verify_private=True)
            if data == old:
                return current
        next_slot = SLOTS[1] if current == SLOTS[0] else SLOTS[0]
        self.remove(next_slot)
        new_file(self.fd, next_slot, data)
        os.fsync(self.fd)
        # Keep both slots on an ambiguous apply. The receipt is durable before
        # calling Plasma, so a separate restore invocation can resolve either.
        self.save(original, current, next_slot)
        self.backend.replace(expected, self.cache / next_slot)
        self.save(original, next_slot, None)
        return next_slot

    def restore(self) -> bool:
        receipt = self.receipt()
        if receipt is None:
            return False
        original, current, pending = receipt
        now = self.backend.read()
        if self.backend.live_image() != now.image:
            raise Refusal("live and stored wallpapers disagree; restore not attempted")
        owned = [self.state(original, slot) for slot in (current, pending) if slot is not None]
        if now in owned:
            self.backend.restore(now, original)
        elif now != original:
            raise Refusal("wallpaper changed outside Xplanet; restore not attempted. Keep the cache and choose the wallpaper manually in Plasma Settings")
        self.remove(RECEIPT)
        os.fsync(self.fd)
        # Retain the two bounded slots. Another activity might still refer to
        # them. This cache is exclusive to the original screen/activity.
        return True
