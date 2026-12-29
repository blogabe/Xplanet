#!/usr/bin/env python3
"""Capability probe and guarded adapter for a single static Hyprland wallpaper.

The native Omarchy shell and hyprpaper are distinct wallpaper owners. A
probe never starts, kills or replaces either one. Managed writes are
experimental pending native guest qualification.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
from dataclasses import dataclass, asdict, replace
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import stat
import time
import sys
from contextlib import contextmanager, nullcontext
from urllib.parse import unquote, urlsplit

from wayland_session import (CacheSession, FRAME_NAME, MAX_BYTES, RECEIPT, Refusal,
                             command, new_file, private, read_regular, runtime_dir,
                             session_lock, verify_png)

STATIC_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".jxl", ".avif"}
TOKEN = re.compile(r"[A-Za-z0-9._-]{1,128}\Z")
FITS = ("cover", "contain", "tile")
BACKENDS = ("auto", "omarchy", "hyprpaper")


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


def local_path(raw: str) -> Path:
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
            or not path.is_file()):
        raise Refusal("requires an existing local wallpaper file")
    return path


def static_path(raw: str) -> Path:
    path = local_path(raw)
    if path.suffix.casefold() not in STATIC_SUFFIXES:
        raise Refusal("requires a static, restorable local wallpaper")
    return path


def hyprpaper_picture(ctl: str, display: Display) -> Path:
    raw = command(ctl, "hyprpaper", "listactive")
    prefix = f"{display.name}: "
    rows = raw.splitlines()
    if len(rows) != 1 or not rows[0].startswith(prefix):
        raise Refusal("hyprpaper did not report one active image for the attached display")
    return local_path(rows[0][len(prefix):])


def omarchy_picture(shell: str, home: Path) -> Path:
    if command(shell, "shell", "ping") != "ok":
        raise Refusal("Omarchy shell is not responding")
    if command(shell, "shell", "desktopReady") != "true":
        raise Refusal("Omarchy desktop is not ready")
    if command(shell, "shell", "themeIntroBusy") != "ready":
        raise Refusal("Omarchy is changing the background; retry when settled")
    selected = local_path(command(shell, "shell", "selectedBackground"))
    link = home / ".local/state/omarchy/current/background"
    if not link.is_symlink() or local_path(str(link)) != selected:
        raise Refusal("Omarchy's selected image and background link disagree")
    return selected


def omarchy_theme(home: Path) -> str:
    # Theme identity is independent of the selected image. A theme can
    # legitimately remember the same path; never restore an old theme over it.
    try:
        raw = read_regular(home / ".local/state/omarchy/current/theme.name", 4096)
    except OSError as exc:
        raise Refusal("Omarchy current theme is not available") from exc
    if not raw.strip():
        raise Refusal("Omarchy current theme is not available")
    return hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class HyprlandPicture:
    # Match the existing bounded transaction receipt shape. The activity is
    # the compositor instance; desktop binds connector and display geometry.
    activity: str
    desktop: str
    plugin: str
    image: str
    theme: str | None = None

    @classmethod
    def parse(cls, raw: str) -> HyprlandPicture:
        try:
            item = cls(**json.loads(raw))
            if (not TOKEN.fullmatch(item.activity)
                    or not re.fullmatch(r"[A-Za-z0-9._-]{1,128}:[0-9]+x[0-9]+:[0-9.]+:[0-7]", item.desktop)
                    or item.plugin not in ("omarchy", *(f"hyprpaper:{fit}" for fit in FITS))
                    or (item.plugin == "omarchy" and (not isinstance(item.theme, str) or not re.fullmatch(r"[0-9a-f]{64}", item.theme)))
                    or (item.plugin != "omarchy" and item.theme is not None)):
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


def choose_backend(requested: str) -> str:
    # OMARCHY_PATH is authoritative, even when its shell is missing. Also
    # refuse generic hyprpaper on a session exposing the native shell.
    omarchy = bool(os.environ.get("OMARCHY_PATH") or shutil.which("omarchy-shell"))
    if requested == "auto":
        return "omarchy" if omarchy else "hyprpaper"
    if requested == "hyprpaper" and omarchy:
        raise Refusal("use the Omarchy native backend; do not fight its shell")
    if requested not in BACKENDS:
        raise Refusal("unknown Hyprland wallpaper backend")
    return requested


class Hyprland:
    def __init__(self, backend: str, fit: str | None = None):
        self.ctl, self.signature = session()
        self.wayland = os.environ["WAYLAND_DISPLAY"]
        self.backend = choose_backend(backend)
        if self.backend == "omarchy":
            if fit is not None:
                raise Refusal("Omarchy controls wallpaper fit; omit --restore-fit")
            self.shell = shutil.which("omarchy-shell")
            if not self.shell:
                raise Refusal("Omarchy's native shell is required")
            self.plugin = "omarchy"
        else:
            self.fit_requested = fit
            self.fit = fit or "cover"
            if self.fit not in FITS:
                raise Refusal("hyprpaper 0.8.5 can set cover, contain, or tile only")
            self.plugin = f"hyprpaper:{self.fit}"

    def adopt_restore_fit(self, plugin: str) -> None:
        if self.backend == "omarchy":
            if plugin != "omarchy":
                raise Refusal("restore receipt belongs to a different wallpaper owner")
            return
        if not plugin.startswith("hyprpaper:") or plugin.split(":", 1)[1] not in FITS:
            raise Refusal("restore receipt belongs to a different wallpaper owner")
        fit = plugin.split(":", 1)[1]
        if self.fit_requested is not None and self.fit_requested != fit:
            raise Refusal("--restore-fit disagrees with saved restore receipt")
        self.fit, self.plugin = fit, plugin

    def previous_instance_gone(self, signature: str) -> bool:
        # A different compositor can coexist with the original. Only a
        # verified logout/relogin (old instance gone) abandons its queue.
        if signature == self.signature:
            return False
        check_instance(self.ctl, self.signature, self.wayland)
        try:
            rows = json.loads(command(self.ctl, "-j", "instances"))
            if not isinstance(rows, list) or any(not isinstance(row, dict)
                    or not isinstance(row.get("instance"), str) for row in rows):
                raise ValueError
            matches = [row for row in rows if row["instance"] == self.signature
                       and row.get("wl_socket") == self.wayland]
            if len(matches) != 1:
                raise ValueError
            return not any(row["instance"] == signature for row in rows)
        except (ValueError, TypeError) as exc:
            raise Refusal("could not establish that the previous compositor exited") from exc

    def cleanup_guard(self):
        return omarchy_lock() if self.backend == "omarchy" else nullcontext()

    def settled(self, timeout: float = 10, *, wanted_image=None, stable_seconds=0.1) -> HyprlandPicture:
        # Never hold the native theme lock while waiting for a queued script
        # that may need that lock. Require repeated matching observations.
        deadline, previous, stable_since = time.monotonic() + timeout, None, None
        while time.monotonic() < deadline:
            try:
                current = self.read()
                if wanted_image is not None and current.image != wanted_image:
                    previous, stable_since = None, None
                elif current == previous and time.monotonic() - stable_since >= stable_seconds:
                    return current
                elif current != previous:
                    previous, stable_since = current, time.monotonic()
            except Refusal:
                previous, stable_since = None, None
            time.sleep(0.1)
        raise Refusal("unconfirmed wallpaper selection; keep the recovery receipt")

    def display(self) -> Display:
        check_instance(self.ctl, self.signature, self.wayland)
        return Display.parse(command(self.ctl, "-j", "monitors"))

    @staticmethod
    def target(display: Display) -> str:
        return f"{display.name}:{display.width}x{display.height}:{display.scale}:{display.transform}"

    def read(self) -> HyprlandPicture:
        display = self.display()
        if self.backend == "omarchy":
            home = Path.home()
            theme = omarchy_theme(home)
            image = omarchy_picture(self.shell, home)
            if omarchy_theme(home) != theme:
                raise Refusal("Omarchy theme changed before confirmation")
        else:
            theme = None
            image = hyprpaper_picture(self.ctl, display)
        return HyprlandPicture(self.signature, self.target(display), self.plugin, image.as_uri(), theme)

    def live_image(self) -> str:
        # Omarchy verifies the selection against its persistent native link;
        # hyprpaper reports the current image from the running IPC service.
        return self.read().image

    def check_original(self, original: HyprlandPicture) -> None:
        original_path = static_path(str(uri_path(original.image)))
        if self.backend == "hyprpaper" and "," in str(original_path):
            raise Refusal("hyprpaper IPC cannot safely restore commas in image paths")

    def replace(self, expected: HyprlandPicture, candidate: Path, *, before_request=lambda: None) -> HyprlandPicture:
        desired = static_path(str(candidate))
        return self._write(expected, desired, before_request=before_request)

    def restore(self, expected: HyprlandPicture, original: HyprlandPicture) -> HyprlandPicture:
        if (original.activity, original.desktop, original.plugin, original.theme) != (expected.activity, expected.desktop, expected.plugin, expected.theme):
            raise Refusal("Hyprland restore target changed")
        self.check_original(original)
        return self._write(expected, uri_path(original.image))

    def _write(self, expected: HyprlandPicture, candidate: Path, *, before_request=lambda: None) -> HyprlandPicture:
        wanted = HyprlandPicture(expected.activity, expected.desktop, expected.plugin, candidate.as_uri(), expected.theme)
        if self.backend == "omarchy":
            with omarchy_lock():
                if self.read() != expected:
                    raise Refusal("Omarchy background changed before apply")
                # Same native shell request used by Omarchy's own command,
                # with no video intro for Xplanet's static frames. The lock
                # also prevents a normal concurrent theme switch.
                before_request()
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
            before_request()
            # Current hyprctl prints nothing on successful hyprpaper IPC.
            # command() checks the exit code; the readback verifies the result.
            command(self.ctl, "hyprpaper", "wallpaper", f"{display.name}, {candidate}, {self.fit}")
            if self.read() != wanted:
                raise Refusal("hyprpaper did not confirm the requested image")
            return wanted


def probe(backend: str) -> dict:
    owner = Hyprland(backend)
    display = owner.display()
    picture = owner.read()
    owner.check_original(picture)
    return {"backend": owner.backend, "display": display.name,
            "width": display.width, "height": display.height,
            "scale": display.scale, "transform": display.transform,
            "static_picture": True}


MAX_FRAMES = 4


class HyprlandSession(CacheSession):
    """Immutable content-addressed frames; unlike Plasma, names are never recycled."""

    def __init__(self, backend, cache, fd):
        super().__init__(backend, cache, fd, label="Hyprland")

    def save(self, original, current, pending, attempted=False):
        self.write_receipt(dict(original=asdict(original), current=current, pending=pending,
                                attempted=attempted))

    def receipt(self):
        try:
            raw = read_regular(RECEIPT, 16384, dir_fd=self.fd, verify_private=True)
        except FileNotFoundError:
            return None
        try:
            state = json.loads(raw)
            if set(state) != {"original", "current", "pending", "attempted"}:
                raise ValueError
            original = HyprlandPicture.parse(json.dumps(state["original"]))
            current, pending, attempted = state["current"], state["pending"], state["attempted"]
            if (original.plugin.split(":", 1)[0] != self.backend.backend
                    or uri_path(original.image).parent == self.cache
                    or any(name is not None and (not isinstance(name, str) or not FRAME_NAME.fullmatch(name))
                           for name in (current, pending))
                    or (current is not None and current == pending)
                    or type(attempted) is not bool or (attempted and pending is None)):
                raise ValueError
            return original, current, pending, attempted
        except (TypeError, ValueError) as exc:
            raise Refusal("invalid Hyprland restore receipt") from exc

    def state(self, original, name):
        return replace(original, image=(self.cache / name).as_uri()) if name else original

    def owned_name(self, picture):
        path = uri_path(picture.image)
        if path.parent == self.cache and FRAME_NAME.fullmatch(path.name):
            return path.name
        return None

    def frames(self):
        return [name for name in os.listdir(self.fd) if FRAME_NAME.fullmatch(name)]

    def prune(self, keep):
        # Hold the native Omarchy lock while checking selection and removing
        # old frames; native theme history falls back when a file no longer
        # exists. Never alter theme state itself. A current or linked frame
        # is kept, even if a user selected it manually.
        with self.backend.cleanup_guard():
            live = self.backend.read()
            keep = set(keep) | {self.owned_name(live)}
            for name in self.frames():
                if name in keep:
                    continue
                info = os.stat(name, dir_fd=self.fd, follow_symlinks=False)
                if not private(info, stat.S_ISREG):
                    raise Refusal("unsafe file in the Hyprland cache")
                # A native transition may have made a hardlink snapshot.
                # Remove only our verified content-addressed name, never the
                # snapshot, and never an active image.
                data = read_regular(name, MAX_BYTES, dir_fd=self.fd)
                if hashlib.sha256(data).hexdigest() != name[6:-4]:
                    raise Refusal("managed frame no longer matches its content identity")
                if self.owned_name(self.backend.read()) != name:
                    os.unlink(name, dir_fd=self.fd)
            os.fsync(self.fd)

    def open(self):
        if self.receipt() is not None:
            raise Refusal("a prior session needs explicit desktop-wayland restore with the same cache")
        original = self.backend.read()
        if self.owned_name(original) or uri_path(original.image).parent == self.cache:
            raise Refusal("the active image is a managed cache frame; choose an unmanaged original")
        self.backend.check_original(original)
        self.prune(set())
        if self.backend.read() != original:
            raise Refusal("desktop selection changed before start")
        return original

    def publish(self, original, current, data):
        expected = self.state(original, current)
        try:
            observed = self.backend.read()
        except Refusal:
            if self.backend.backend != "omarchy":
                raise
            # A brief shell restart is not a manual wallpaper change.
            observed = self.backend.settled()
        if observed != expected:
            raise Refusal("desktop selection changed; wallpaper ownership was not taken")
        if current:
            old = read_regular(current, MAX_BYTES, dir_fd=self.fd, verify_private=True)
            if hashlib.sha256(old).hexdigest() != current[6:-4]:
                raise Refusal("managed frame no longer matches its content identity")
            # Same renderer and scene emit deterministic file PNGs. Byte
            # equality is sufficient; a different encoding may harmlessly
            # refresh identical pixels rather than decoding them in Python.
            if old == data:
                self.prune({current})
                return current
        verify_png(data)
        name = f"frame-{hashlib.sha256(data).hexdigest()}.png"
        # The previous frame survives until the next refresh. Do not remove
        # a potentially displayed frame when a native request is uncertain.
        self.prune({current, name})
        if len(self.frames()) >= MAX_FRAMES and name not in self.frames():
            raise Refusal("too many retained Hyprland frames; recover before retrying")
        try:
            saved = read_regular(name, MAX_BYTES, dir_fd=self.fd, verify_private=True)
        except FileNotFoundError:
            new_file(self.fd, name, data)
            os.fsync(self.fd)
        else:
            if saved != data:
                raise Refusal("immutable Hyprland frame name contains different bytes")
        # Distinguish a crash before attempting the IPC from one during it.
        self.save(original, current, name)
        self.backend.replace(expected, self.cache / name,
                             before_request=lambda: self.save(original, current, name, attempted=True))
        self.save(original, name, None)
        # Keep the current and previous frame until the next refresh.
        return name

    def restore(self, *, explicit=False):
        record = self.receipt()
        if record is None:
            return False
        original, current, pending, attempted = record
        self.backend.adopt_restore_fit(original.plugin)
        if self.backend.signature != original.activity:
            if not explicit:
                raise Refusal("compositor changed; run explicit restore in the logged-in session")
            if not self.backend.previous_instance_gone(original.activity):
                raise Refusal("original compositor still running; keep its recovery receipt")
            # The old compositor and queue are gone. Neither a never-sent
            # request nor an abandoned one can block recovery in this session.
            attempted = False
        # A queued Omarchy selection must actually become current, not just
        # produce an old settled image while the pending script still waits.
        wanted = ((self.cache / pending).as_uri()
                  if pending and attempted and self.backend.backend == "omarchy" else None)
        now = self.backend.settled(wanted_image=wanted) if pending else self.backend.read()
        if now.desktop != original.desktop:
            raise Refusal("restore display changed; keep the receipt and cache")
        if now.activity != original.activity:
            if not explicit:
                raise Refusal("compositor changed; run explicit restore in the logged-in session")
            # Rebind only an exact matching display in the verified new
            # session. Never overwrite an unrelated wallpaper after login.
            original = replace(original, activity=now.activity)
        owned = {self.state(original, name) for name in (current, pending) if name}
        if pending and attempted and self.backend.backend == "omarchy" and now != self.state(original, pending):
            # A native queued request could still land after the old or an
            # unrelated image appears. Preserve journal and bytes; do not
            # guess that a successful IPC exit or transient link proves it.
            raise Refusal("unconfirmed Omarchy switch; keep receipt and cache until the pending image settles")
        if now in owned:
            # The attempted publish is settled; keep the owned frame as the
            # current record if the restore itself is interrupted.
            self.save(original, self.owned_name(now), None)
            self.backend.restore(now, original)
        elif now != original:
            print("Xplanet Hyprland: wallpaper changed outside Xplanet; leaving it alone", file=sys.stderr)
        # Ordinary Omarchy image transitions may still read the preceding
        # image after the selected path/link agree. Give them a bounded
        # quiet interval and recheck in the native lock before unlinking.
        if self.backend.backend == "omarchy":
            self.backend.settled(stable_seconds=1.5)
        self.prune(set())
        self.remove(RECEIPT)
        os.fsync(self.fd)
        return True
