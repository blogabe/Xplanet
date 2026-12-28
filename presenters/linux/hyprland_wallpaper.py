#!/usr/bin/env python3
"""Read-only capability probe for a single static Hyprland wallpaper.

The native Omarchy shell and hyprpaper are distinct wallpaper owners. A
probe never starts, kills or replaces either one. Managed writes are not
exposed until the native guest qualification is complete.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from gnome_wallpaper import Refusal

STATIC_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".jxl", ".avif"}
TOKEN = re.compile(r"[A-Za-z0-9._-]{1,256}\Z")


def command(*argv: str) -> str:
    try:
        result = subprocess.run(argv, check=True, capture_output=True, timeout=5,
                                text=True, stdin=subprocess.DEVNULL)
    except (OSError, UnicodeError, subprocess.SubprocessError) as exc:
        raise Refusal("wallpaper owner did not return a usable reply") from exc
    if len(result.stdout) > 65536:
        raise Refusal("wallpaper owner returned an oversized reply")
    return result.stdout.strip()


def session() -> tuple[str, str]:
    signature = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", "")
    if (sys.platform != "linux" or os.geteuid() == 0
            or os.environ.get("XDG_SESSION_TYPE") != "wayland"
            or not os.environ.get("WAYLAND_DISPLAY")
            or not TOKEN.fullmatch(signature)):
        raise Refusal("requires the local non-root Hyprland Wayland session")
    ctl = shutil.which("hyprctl")
    if not ctl:
        raise Refusal("hyprctl is required")
    return ctl, signature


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
    if not path.is_file() or path.suffix.casefold() not in STATIC_SUFFIXES:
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
    if command(shell, "shell", "themeIntroBusy") != "ready":
        raise Refusal("Omarchy is changing the background; retry when settled")
    selected = static_path(command(shell, "shell", "selectedBackground"))
    link = home / ".local/state/omarchy/current/background"
    if not link.is_symlink() or static_path(str(link)) != selected:
        raise Refusal("Omarchy's selected image and background link disagree")
    return selected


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
    except Refusal as exc:
        print(f"Xplanet Hyprland: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
