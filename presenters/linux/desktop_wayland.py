#!/usr/bin/env python3
"""Explicit foreground Linux Wayland sessions; never installs a login job."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import asdict
import json
import os
import sys

from wayland_session import (Refusal, absolute, cache_locked, foreground, interval,
                             session_lock, wayland_socket)
import plasma_wallpaper as plasma
import hyprland_wallpaper as hyprland
import gnome_wallpaper as gnome
import layer_wallpaper as layer


def desktop_name():
    tokens = set(os.environ.get("XDG_CURRENT_DESKTOP", "").casefold().split(":"))
    matches = set()
    for names, desktop in (({"kde", "plasma"}, "plasma"), ({"gnome"}, "gnome"),
                           ({"hyprland", "omarchy"}, "hyprland"),
                           ({"sway"}, "sway"), ({"niri"}, "niri")):
        if names & tokens:
            matches.add(desktop)
    if len(matches) != 1:
        raise Refusal("unsupported or ambiguous Wayland desktop; use render for image output")
    return matches.pop()


def select(fit):
    socket = wayland_socket()
    desktop = desktop_name()
    if desktop != "hyprland" and fit is not None:
        raise Refusal("--restore-fit is only for plain Hyprland with hyprpaper")
    if desktop == "plasma":
        backend = plasma.Plasma(plasma.session_command(), socket)
        backend.guard()
        return socket, desktop, backend, plasma.PlasmaSession, plasma.OWNER
    if desktop == "gnome":
        gnome.require_session()
        backend = gnome.GnomeBackend()
        backend.read()
        return socket, desktop, backend, gnome.GnomeSession, gnome.OWNER
    if desktop == "hyprland":
        requested = "omarchy" if "omarchy" in os.environ.get("XDG_CURRENT_DESKTOP", "").casefold().split(":") else "auto"
        backend = hyprland.Hyprland(requested, fit)
        # Native selection is verified before considering the desktop ready.
        # No fallback from an identified but unresponsive Omarchy shell.
        backend.read()
        owner = f"xplanet-hyprland-{backend.backend}-managed-v2\n".encode("ascii")
        return socket, desktop, backend, hyprland.HyprlandSession, owner
    backend = layer.LayerBackend(desktop)
    backend.display()
    return socket, desktop, backend, layer.LayerSession, layer.OWNER


def probe(desktop, backend):
    if desktop == "plasma":
        state = backend.read()
        if state.plugin != plasma.PICTURE or backend.live_image() != state.image:
            raise Refusal("requires a restorable static Plasma wallpaper")
        backend.check_original(state)
        return dict(desktop=desktop, backend="plasma", display=backend.geometry())
    if desktop == "gnome":
        state = backend.read()
        if not all(state["settings"]["writable"]) or state["settings"]["options"] == "none":
            raise Refusal("GNOME background is disabled or wallpaper settings are locked")
        return dict(desktop=desktop, backend="gnome", display=state["display"])
    if desktop == "hyprland":
        display = backend.display()
        picture = backend.read()
        backend.check_original(picture)
        return dict(desktop=desktop, backend=backend.backend, display=asdict(display))
    backend.require_swaybg()
    return dict(desktop=desktop, backend="swaybg", display=asdict(backend.display()),
                confirmation="process liveness only; not a presentation acknowledgment")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    verbs = parser.add_subparsers(dest="verb", required=True)
    verbs.add_parser("probe", help="inspect and select an adapter without changing wallpaper")
    start = verbs.add_parser("run", help="refresh until Ctrl-C or SIGTERM")
    stop = verbs.add_parser("restore", help="recover an interrupted managed session")
    for sub in (start, stop):
        sub.add_argument("--cache", type=absolute, required=True, help="dedicated private cache")
        sub.add_argument("--restore-fit", choices=hyprland.FITS, help="hyprpaper original fit (saved in receipt)")
    start.add_argument("--renderer", type=absolute, required=True)
    start.add_argument("--scene", type=absolute, required=True)
    start.add_argument("--project-root", type=absolute, required=True)
    start.add_argument("--interval", type=interval, default=300)
    args = parser.parse_args(argv)
    try:
        socket, desktop, backend, session_type, owner = select(getattr(args, "restore_fit", None))
        if args.verb == "probe":
            print(json.dumps(probe(desktop, backend)))
            return 0
        if desktop == "hyprland" and backend.backend == "hyprpaper" and "," in str(args.cache):
            raise Refusal("hyprpaper IPC cannot represent a cache path containing a comma")
        with ExitStack() as locks:
            locks.enter_context(session_lock(f"socket-{socket}"))
            if desktop == "gnome":
                # dconf is shared by the same user across display sessions.
                locks.enter_context(session_lock("gnome-settings"))
            fd = locks.enter_context(cache_locked(args.cache, owner=owner))
            session = session_type(backend, args.cache, fd)
            if args.verb == "restore":
                if desktop == "hyprland":
                    session.restore(explicit=True)
                else:
                    session.restore()
            else:
                foreground(args, session)
    except (OSError, ValueError, Refusal) as exc:
        print(f"Xplanet Wayland: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
