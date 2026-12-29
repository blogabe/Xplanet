#!/usr/bin/env python3
"""Capability probe and guarded adapter for a single static Hyprland wallpaper.

The native Omarchy shell and hyprpaper are distinct wallpaper owners. A
probe never starts, kills or replaces either one. Managed writes are
experimental pending native guest qualification.
"""
from __future__ import annotations

import argparse
import fcntl
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import stat
import time
import sys
from contextlib import contextmanager
from urllib.parse import unquote, urlsplit

from gnome_wallpaper import Refusal

STATIC_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".jxl", ".avif"}
TOKEN = re.compile(r"[A-Za-z0-9._-]{1,128}\Z")
FITS = ("cover", "contain", "tile", "fill")


def command(*argv: str) -> str:
    try:
        result = subprocess.run(argv, check=True, capture_output=True, timeout=5,
                                text=True, stdin=subprocess.DEVNULL)
    except (OSError, UnicodeError, subprocess.SubprocessError) as exc:
        raise Refusal("wallpaper owner did not return a usable reply") from exc
    if len(result.stdout) > 65536:
        raise Refusal("wallpaper owner returned an oversized reply")
    return result.stdout.rstrip("\r\n")


def session() -> tuple[str, str]:
    signature = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", "")
    wayland = os.environ.get("WAYLAND_DISPLAY", "")
    if (sys.platform != "linux" or os.geteuid() == 0
            or os.environ.get("XDG_SESSION_TYPE") != "wayland"
            or not TOKEN.fullmatch(wayland)
            or not TOKEN.fullmatch(signature)):
        raise Refusal("requires the local non-root Hyprland Wayland session")
    ctl = shutil.which("hyprctl")
    if not ctl:
        raise Refusal("hyprctl is required")
    check_instance(ctl, signature, wayland)
    return ctl, signature


def runtime_dir() -> Path:
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", ""))
    if not runtime.is_absolute() or runtime.resolve() != runtime:
        raise Refusal("expected a canonical private Wayland runtime directory")
    info = runtime.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise Refusal("unsafe Wayland runtime directory")
    return runtime


def check_instance(ctl: str, signature: str, wayland: str) -> None:
    runtime = runtime_dir()
    try:
        for socket in (runtime / wayland, runtime / "hypr" / signature / ".socket.sock"):
            info = socket.lstat()
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
                raise ValueError
        rows = json.loads(command(ctl, "-j", "instances"))
        if not isinstance(rows, list) or len([row for row in rows if isinstance(row, dict)
                and row.get("instance") == signature and row.get("wl_socket") == wayland]) != 1:
            raise ValueError
    except (OSError, ValueError, TypeError) as exc:
        raise Refusal("Wayland socket and Hyprland instance do not match") from exc


@dataclass(frozen=True)
class Display:
    name: str
    width: int
    height: int
    scale: float
    transform: int

    @classmethod
    def parse(cls, raw: str) -> Display:
        try:
            items = json.loads(raw)
            if not isinstance(items, list) or len(items) != 1:
                raise ValueError
            row = items[0]
            name, width, height, scale, transform = (row[k] for k in
                                                      ("name", "width", "height", "scale", "transform"))
            if (not isinstance(name, str) or not TOKEN.fullmatch(name)
                    or type(width) is not int or type(height) is not int
                    or not 1 <= width <= 32768 or not 1 <= height <= 32768
                    or type(scale) not in (int, float) or not 0.1 <= scale <= 8
                    or type(transform) is not int or not 0 <= transform <= 7
                    or row.get("disabled", False) or row.get("mirrorOf", "none") not in ("", "none", None)):
                raise ValueError
            return cls(name, width, height, float(scale), transform)
        except (ValueError, KeyError, TypeError) as exc:
            raise Refusal("requires exactly one active, non-mirrored Hyprland display") from exc


def static_path(raw: str) -> Path:
    if not raw or any(ord(char) < 32 or ord(char) == 127 for char in raw):
        raise Refusal("wallpaper path is not a plain, single-line local image")
    path = Path(raw)
    if not path.is_absolute():
        raise Refusal("wallpaper path must be absolute")
    try:
        path = path.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise Refusal("the active wallpaper is no longer available") from exc
    if (str(path) != str(path).strip() or any(ord(char) < 32 or ord(char) == 127 for char in str(path))
            or not path.is_file() or path.suffix.casefold() not in STATIC_SUFFIXES):
        raise Refusal("requires a static, restorable local wallpaper")
    return path


def hyprpaper_picture(ctl: str, display: Display) -> Path:
    raw = command(ctl, "hyprpaper", "listactive")
    prefix = f"{display.name}: "
    rows = raw.splitlines()
    if len(rows) != 1 or not rows[0].startswith(prefix):
        raise Refusal("hyprpaper did not report one active image for the attached display")
    return static_path(rows[0][len(prefix):])


def omarchy_picture(shell: str, home: Path) -> Path:
    if command(shell, "shell", "ping") != "ok":
        raise Refusal("Omarchy shell is not responding")
    if command(shell, "shell", "desktopReady") != "true":
        raise Refusal("Omarchy desktop is not ready")
    if command(shell, "shell", "themeIntroBusy") != "ready":
        raise Refusal("Omarchy is changing the background; retry when settled")
    selected = static_path(command(shell, "shell", "selectedBackground"))
    link = home / ".local/state/omarchy/current/background"
    if not link.is_symlink() or static_path(str(link)) != selected:
        raise Refusal("Omarchy's selected image and background link disagree")
    return selected


@dataclass(frozen=True)
class HyprlandPicture:
    # Match the existing bounded transaction receipt shape. The activity is
    # the compositor instance; desktop binds connector and display geometry.
    activity: str
    desktop: str
    plugin: str
    image: str

    @classmethod
    def parse(cls, raw: str) -> HyprlandPicture:
        try:
            item = cls(**json.loads(raw))
            if (not TOKEN.fullmatch(item.activity)
                    or not re.fullmatch(r"[A-Za-z0-9._-]{1,128}:[0-9]+x[0-9]+:[0-9.]+:[0-7]", item.desktop)
                    or item.plugin not in ("omarchy", *(f"hyprpaper:{fit}" for fit in FITS))):
                raise ValueError
            uri_path(item.image)
            return item
        except (ValueError, TypeError) as exc:
            raise Refusal("invalid Hyprland restore receipt") from exc


def uri_path(uri: str) -> Path:
    parts = urlsplit(uri)
    if parts.scheme != "file" or parts.netloc or parts.query or parts.fragment:
        raise ValueError("expected a local file URI")
    path = Path(unquote(parts.path, errors="strict"))
    if not path.is_absolute():
        raise ValueError("expected an absolute path")
    return path


@contextmanager
def omarchy_lock():
    # Omarchy 4.6.3 uses this per-user lock for native theme/bg changes.
    runtime = runtime_dir()
    fd = os.open(runtime / "omarchy-theme-set.lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1:
            raise Refusal("unsafe Omarchy theme lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Refusal("Omarchy is changing its theme; do not overwrite it") from exc
        yield
    finally:
        os.close(fd)


@contextmanager
def session_lock(signature: str):
    # Separate cache paths must not acquire the same display simultaneously.
    if not TOKEN.fullmatch(signature):
        raise Refusal("invalid Hyprland instance")
    path = runtime_dir() / f"xplanet-hyprland-{signature}.lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
            raise Refusal("unsafe Xplanet Hyprland session lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Refusal("another Xplanet Hyprland session owns this display") from exc
        yield
    finally:
        os.close(fd)


class Hyprland:
    def __init__(self, backend: str, fit: str | None = None):
        self.ctl, self.signature = session()
        self.wayland = os.environ["WAYLAND_DISPLAY"]
        self.backend = backend
        if backend == "omarchy":
            if fit is not None:
                raise Refusal("Omarchy controls wallpaper fit; omit --original-fit")
            self.shell = shutil.which("omarchy-shell")
            if not self.shell:
                raise Refusal("Omarchy's native shell is required")
            self.plugin = "omarchy"
        else:
            if shutil.which("omarchy-shell"):
                raise Refusal("use the Omarchy native backend; do not fight its shell")
            if fit not in FITS:
                raise Refusal("hyprpaper requires --original-fit to preserve the user-confirmed current fit mode")
            self.fit = fit
            self.plugin = f"hyprpaper:{fit}"

    def display(self) -> Display:
        check_instance(self.ctl, self.signature, self.wayland)
        return Display.parse(command(self.ctl, "-j", "monitors"))

    @staticmethod
    def target(display: Display) -> str:
        return f"{display.name}:{display.width}x{display.height}:{display.scale}:{display.transform}"

    def read(self) -> HyprlandPicture:
        display = self.display()
        image = (omarchy_picture(self.shell, Path.home()) if self.backend == "omarchy"
                 else hyprpaper_picture(self.ctl, display))
        return HyprlandPicture(self.signature, self.target(display), self.plugin, image.as_uri())

    def live_image(self) -> str:
        # Omarchy verifies the selection against its persistent native link;
        # hyprpaper reports the current image from the running IPC service.
        return self.read().image

    def check_original(self, original: HyprlandPicture) -> None:
        original_path = static_path(str(uri_path(original.image)))
        if self.backend == "hyprpaper" and "," in str(original_path):
            raise Refusal("hyprpaper IPC cannot safely restore commas in image paths")

    def replace(self, expected: HyprlandPicture, candidate: Path) -> HyprlandPicture:
        desired = static_path(str(candidate))
        return self._write(expected, desired)

    def restore(self, expected: HyprlandPicture, original: HyprlandPicture) -> HyprlandPicture:
        if (original.activity, original.desktop, original.plugin) != (expected.activity, expected.desktop, expected.plugin):
            raise Refusal("Hyprland restore target changed")
        self.check_original(original)
        return self._write(expected, uri_path(original.image))

    def _write(self, expected: HyprlandPicture, candidate: Path) -> HyprlandPicture:
        wanted = HyprlandPicture(expected.activity, expected.desktop, expected.plugin, candidate.as_uri())
        if self.backend == "omarchy":
            with omarchy_lock():
                if self.read() != expected:
                    raise Refusal("Omarchy background changed before apply")
                # Same native shell request used by Omarchy's own command,
                # with no video intro for Xplanet's static frames. The lock
                # also prevents a normal concurrent theme switch.
                if command(self.shell, "shell", "switchBackground", str(candidate), "") != "ok":
                    raise Refusal("Omarchy did not accept the requested image")
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    try:
                        if self.read() == wanted:
                            return wanted
                    except Refusal:
                        pass
                    time.sleep(0.1)
                raise Refusal("Omarchy did not confirm the requested image")
        else:
            # Current hyprpaper IPC has no atomic compare-and-set. Recheck
            # immediately before the write, and verify afterward; never kill
            # or start the user's wallpaper daemon. Fit is explicit because
            # listactive does not report it.
            display = self.display()
            if self.target(display) != expected.desktop or self.read() != expected:
                raise Refusal("Hyprland wallpaper or display changed before apply")
            if "," in str(candidate):
                raise Refusal("hyprpaper IPC cannot safely represent commas in image paths")
            if command(self.ctl, "hyprpaper", "wallpaper", f"{display.name}, {candidate}, {self.fit}") != "ok":
                raise Refusal("hyprpaper did not accept the requested image")
            if self.read() != wanted:
                raise Refusal("hyprpaper did not confirm the requested image")
            return wanted


def probe(backend: str) -> dict:
    ctl, _ = session()
    display = Display.parse(command(ctl, "-j", "monitors"))
    if backend == "omarchy":
        shell = shutil.which("omarchy-shell")
        if not shell:
            raise Refusal("Omarchy's native shell is required")
        omarchy_picture(shell, Path.home())
    else:
        if shutil.which("omarchy-shell"):
            raise Refusal("use the Omarchy native backend; do not fight its shell")
        hyprpaper_picture(ctl, display)
    return {"backend": backend, "display": display.name,
            "width": display.width, "height": display.height,
            "scale": display.scale, "transform": display.transform,
            "static_picture": True}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("hyprpaper", "omarchy"), required=True)
    parser.add_argument("--probe", action="store_true", required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(probe(args.backend)))
    except (OSError, ValueError, Refusal) as exc:
        print(f"Xplanet Hyprland: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
