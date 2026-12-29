#!/usr/bin/env python3
"""Opt-in foreground wallpaper refresh for one Plasma Wayland desktop."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import resource
import signal
import stat
import subprocess
import sys
import tempfile
import time
from typing import Callable

from wayland_session import (CacheSession, MAX_BYTES, RECEIPT, RenderFailure, absolute, cache_locked,
                             foreground, interval, new_file, read_regular, run, session_lock, wayland_socket)
from plasma_wallpaper import PICTURE, Picture, Plasma, Refusal, session_command

OWNER = b"xplanet-plasma-managed-v1\n"
TARGET = "target.json"
SLOTS = ("frame-a.png", "frame-b.png")


class Session(CacheSession):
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
            raise Refusal("a prior session needs explicit restore; use desktop-plasma restore --cache with this same cache")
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    verbs = parser.add_subparsers(dest="verb", required=True)
    start = verbs.add_parser("run", help="take over until SIGINT or SIGTERM")
    stop = verbs.add_parser("restore", help="recover an interrupted managed session")
    for sub in (start, stop):
        sub.add_argument("--cache", type=absolute, required=True, help="dedicated private cache")
    start.add_argument("--renderer", type=absolute, required=True)
    start.add_argument("--scene", type=absolute, required=True)
    start.add_argument("--project-root", type=absolute, required=True)
    start.add_argument("--interval", type=interval, default=300)
    args = parser.parse_args()
    try:
        backend = Plasma(session_command())
        with session_lock(wayland_socket()), cache_locked(args.cache, owner=OWNER) as fd:
            session = Session(backend, args.cache, fd)
            if args.verb == "restore":
                session.restore()
            else:
                foreground(args, session)
    except (OSError, Refusal) as exc:
        print(f"Xplanet Plasma: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
