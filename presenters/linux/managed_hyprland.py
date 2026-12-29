#!/usr/bin/env python3
"""Experimental opt-in foreground wallpaper session on one Hyprland display."""
from __future__ import annotations

import argparse
from dataclasses import asdict, replace
import hashlib
import json
import os
from pathlib import Path
import signal
import stat
import struct
import sys
import zlib

from gnome_wallpaper import (FRAME_NAME, MAX_BYTES, Refusal, cache_locked,
                            new_file, private, read_regular, verify_png)
from hyprland_wallpaper import BACKENDS, FITS, Hyprland, HyprlandPicture, probe, session_lock, uri_path
from managed_plasma import RECEIPT, Session, absolute, interval, run

MAX_FRAMES = 4


def filtered_pixels(data: bytes):
    """Return the bounded, already validated PNG row stream and dimensions."""
    verify_png(data)
    width, height, _, color = struct.unpack_from(">IIBB", data, 16)
    pos, chunks = 8, []
    while pos < len(data):
        size, kind = struct.unpack_from(">I4s", data, pos)
        if kind == b"IDAT":
            chunks.append(memoryview(data)[pos + 8:pos + 8 + size])
        pos += size + 12
    # verify_png checked the full inflated length, dimensions and filters.
    return (width, height, 3 if color == 2 else 4), zlib.decompress(b"".join(chunks))


def unpack_rows(shape, raw):
    width, height, channels = shape
    stride = width * channels
    previous = bytearray(stride)
    for y in range(height):
        offset = y * (stride + 1)
        kind = raw[offset]
        row = bytearray(raw[offset + 1:offset + 1 + stride])
        if kind:
            for i, value in enumerate(row):
                left = row[i - channels] if i >= channels else 0
                up = previous[i]
                diagonal = previous[i - channels] if i >= channels else 0
                if kind == 1:
                    predictor = left
                elif kind == 2:
                    predictor = up
                elif kind == 3:
                    predictor = (left + up) // 2
                else:
                    p = left + up - diagonal
                    a, b, c = abs(p - left), abs(p - up), abs(p - diagonal)
                    predictor = left if a <= b and a <= c else up if b <= c else diagonal
                row[i] = (value + predictor) & 255
        yield row
        previous = row


def same_pixels(first: bytes, second: bytes) -> bool:
    if first == second:
        return True
    a, left = filtered_pixels(first)
    b, right = filtered_pixels(second)
    if a != b:
        return False
    if left == right:
        return True  # e.g. different compression or ancillary chunks
    return all(x == y for x, y in zip(unpack_rows(a, left), unpack_rows(b, right), strict=True))


class HyprlandSession(Session):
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
            raise Refusal("a prior session needs explicit desktop-hyprland restore with the same cache")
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
        if self.backend.read() != expected:
            raise Refusal("desktop selection changed; wallpaper ownership was not taken")
        if current:
            old = read_regular(current, MAX_BYTES, dir_fd=self.fd, verify_private=True)
            if hashlib.sha256(old).hexdigest() != current[6:-4]:
                raise Refusal("managed frame no longer matches its content identity")
            if same_pixels(old, data):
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    verbs = parser.add_subparsers(dest="verb", required=True)
    check = verbs.add_parser("probe", help="inspect a static wallpaper without changing it")
    check.add_argument("--backend", choices=BACKENDS, default="auto")
    start = verbs.add_parser("run", help="take over until SIGINT or SIGTERM")
    stop = verbs.add_parser("restore", help="recover an interrupted managed session")
    for sub in (start, stop):
        sub.add_argument("--cache", type=absolute, required=True)
        sub.add_argument("--backend", choices=BACKENDS, default="auto")
        sub.add_argument("--restore-fit", choices=FITS, help="hyprpaper original fit (default cover; saved on restore)")
    start.add_argument("--renderer", type=absolute, required=True)
    start.add_argument("--scene", type=absolute, required=True)
    start.add_argument("--project-root", type=absolute, required=True)
    start.add_argument("--interval", type=interval, default=300)
    args = parser.parse_args()
    try:
        if args.verb == "probe":
            print(json.dumps(probe(args.backend)))
            return 0
        backend = Hyprland(args.backend, args.restore_fit)
        if backend.backend == "hyprpaper" and "," in str(args.cache):
            raise Refusal("hyprpaper IPC cannot represent a cache path containing a comma")
        owner = f"xplanet-hyprland-{backend.backend}-managed-v2\n".encode("ascii")
        with session_lock(backend.signature), cache_locked(args.cache, owner=owner) as fd:
            managed = HyprlandSession(backend, args.cache, fd)
            if args.verb == "restore":
                managed.restore(explicit=True)
            else:
                stopped = False

                def stop_requested(_signo, _frame):
                    nonlocal stopped
                    stopped = True

                for sig in (signal.SIGINT, signal.SIGTERM):
                    signal.signal(sig, stop_requested)
                run(args, managed, lambda: stopped)
    except (OSError, ValueError, Refusal) as exc:
        print(f"Xplanet Hyprland: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
