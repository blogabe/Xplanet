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

from gnome_wallpaper import MAX_BYTES, cache_locked, new_file, private, read_regular, verify_png
from plasma_wallpaper import PICTURE, Picture, Plasma, Refusal, session_command

OWNER = b"xplanet-plasma-managed-v1\n"
RECEIPT = "restore.json"
TARGET = "target.json"
DRAFT = ".restore-new"
SCRATCH = ".render.png"
SLOTS = ("frame-a.png", "frame-b.png")


class RenderFailure(Exception):
    pass


class Session:
    def __init__(self, backend: Plasma, cache: Path, fd: int, *,
                 picture_type=Picture, picture_plugin=PICTURE, label="Plasma",
                 route="desktop-plasma", retain_pending=False):
        self.picture_type, self.picture_plugin = picture_type, picture_plugin
        self.label, self.route = label, route
        self.retain_pending = retain_pending
        self.backend, self.cache, self.fd = backend, cache, fd
        self.slots = {name: (cache / name).as_uri() for name in SLOTS}

    def remove(self, name: str) -> None:
        try:
            st = os.stat(name, dir_fd=self.fd, follow_symlinks=False)
        except FileNotFoundError:
            return
        if not private(st, stat.S_ISREG) or st.st_nlink != 1:
            raise Refusal(f"unsafe file in the {self.label} cache: {name}")
        os.unlink(name, dir_fd=self.fd)

    def save(self, original: Picture, current: str | None, pending: str | None) -> None:
        body = dict(original=asdict(original), current=current, pending=pending)
        self.remove(DRAFT)
        new_file(self.fd, DRAFT, json.dumps(body).encode("utf-8"))
        os.replace(DRAFT, RECEIPT, src_dir_fd=self.fd, dst_dir_fd=self.fd)
        os.fsync(self.fd)

    def receipt(self) -> tuple[Picture, str | None, str | None] | None:
        try:
            raw = read_regular(RECEIPT, 16384, dir_fd=self.fd, verify_private=True)
        except FileNotFoundError:
            return None
        try:
            state = json.loads(raw)
            if set(state) != {"original", "current", "pending"}:
                raise ValueError
            original = self.picture_type.parse(json.dumps(state["original"]))
            current, pending = state["current"], state["pending"]
            if (original.plugin != self.picture_plugin or original.image in self.slots.values()
                    or current not in (None, *SLOTS) or pending not in (None, *SLOTS)
                    or (current is not None and current == pending)):
                raise ValueError
            return original, current, pending
        except (TypeError, ValueError) as exc:
            raise Refusal(f"invalid {self.label} restore receipt") from exc

    def state(self, original: Picture, slot: str | None) -> Picture:
        return self.picture_type(original.activity, original.desktop, original.plugin,
                       self.slots[slot] if slot is not None else original.image)

    def open(self) -> Picture:
        if self.receipt() is not None:
            raise Refusal(f"a prior session needs explicit restore; use {self.route} restore with this same cache")
        original = self.backend.read()
        if original.plugin != self.picture_plugin or original.image in self.slots.values():
            raise Refusal("the active wallpaper is not an unmanaged static picture")
        if self.backend.live_image() != original.image:
            raise Refusal("live and stored wallpapers disagree")
        self.backend.check_original(original)
        target = json.dumps([original.activity, original.desktop]).encode("utf-8")
        if len(target) > 256:
            raise Refusal("wallpaper target identity exceeds receipt bounds")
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

    def restore(self, *, automatic=False) -> bool:
        receipt = self.receipt()
        if receipt is None:
            return False
        original, current, pending = receipt
        if self.retain_pending and pending is not None and automatic:
            raise Refusal("unconfirmed wallpaper change; keep the cache and recover explicitly after the shell settles")
        now = self.backend.read()
        if self.retain_pending and pending is not None and now != self.state(original, pending):
            raise Refusal("unconfirmed wallpaper change; keep the cache and verify the settled wallpaper manually")
        if self.backend.live_image() != now.image:
            raise Refusal("live and stored wallpapers disagree; restore not attempted")
        owned = [self.state(original, slot) for slot in (current, pending) if slot is not None]
        if now in owned:
            self.backend.restore(now, original)
        elif now != original:
            raise Refusal(f"wallpaper changed outside Xplanet; restore not attempted. Keep the cache and choose the wallpaper manually in {self.label} settings")
        self.remove(RECEIPT)
        os.fsync(self.fd)
        # Retain the two bounded slots. Another activity might still refer to
        # them. This cache is exclusive to the original screen/activity.
        return True


def limit_render_size() -> None:
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_BYTES, MAX_BYTES))


def render(args: argparse.Namespace, session: Session) -> bytes:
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
        with tempfile.TemporaryDirectory(prefix="xplanet-plasma-version-") as folder:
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


def run(args: argparse.Namespace, session: Session, stopped: Callable[[], bool]) -> None:
    original = session.open()
    log_identity(args)
    current = None
    try:
        while not stopped():
            try:
                frame = render(args, session)
            except RenderFailure as exc:
                if current is None:
                    raise Refusal("initial render failed; wallpaper was not changed") from exc
                print(f"Xplanet {session.label}: render failed; retaining last good frame", file=sys.stderr, flush=True)
            else:
                if not stopped():
                    current = session.publish(original, current, frame)
                    print(f"Xplanet {session.label}: frame ready ({current})", flush=True)
            deadline = time.monotonic() + args.interval
            while not stopped():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(remaining, 0.25))
    finally:
        session.restore(automatic=True)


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
        with cache_locked(args.cache, owner=OWNER) as fd:
            session = Session(backend, args.cache, fd)
            if args.verb == "restore":
                session.restore()
            else:
                stopped = False

                def stop_requested(_signo, _frame):
                    nonlocal stopped
                    stopped = True

                for sig in (signal.SIGINT, signal.SIGTERM):
                    signal.signal(sig, stop_requested)
                run(args, session, lambda: stopped)
    except (OSError, Refusal) as exc:
        print(f"Xplanet Plasma: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
