#!/usr/bin/env python3
"""Experimental opt-in foreground wallpaper session on one Hyprland display."""
from __future__ import annotations

import argparse
import signal
import sys

from gnome_wallpaper import Refusal, cache_locked
from hyprland_wallpaper import FITS, Hyprland, HyprlandPicture
from managed_plasma import Session, absolute, interval, run


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    verbs = parser.add_subparsers(dest="verb", required=True)
    start = verbs.add_parser("run", help="take over until SIGINT or SIGTERM")
    stop = verbs.add_parser("restore", help="recover an interrupted managed session")
    for sub in (start, stop):
        sub.add_argument("--cache", type=absolute, required=True)
        sub.add_argument("--backend", choices=("omarchy", "hyprpaper"), required=True)
        sub.add_argument("--original-fit", choices=FITS, help="Required for hyprpaper: preserve existing fit")
    start.add_argument("--renderer", type=absolute, required=True)
    start.add_argument("--scene", type=absolute, required=True)
    start.add_argument("--project-root", type=absolute, required=True)
    start.add_argument("--interval", type=interval, default=300)
    args = parser.parse_args()
    try:
        backend = Hyprland(args.backend, args.original_fit)
        owner = f"xplanet-hyprland-{backend.plugin}-managed-v1\n".encode("ascii")
        with cache_locked(args.cache, owner=owner) as fd:
            managed = Session(backend, args.cache, fd, picture_type=HyprlandPicture,
                              picture_plugin=backend.plugin, label="Hyprland", route="desktop-hyprland")
            if args.verb == "restore":
                managed.restore()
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
