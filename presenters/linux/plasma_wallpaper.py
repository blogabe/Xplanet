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
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

from gnome_wallpaper import Refusal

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
    def __init__(self, qdbus: str):
        self.qdbus = qdbus

    def call(self, args: list[str]) -> str:
        try:
            proc = subprocess.run(
                [self.qdbus, *args],
                capture_output=True, text=True, check=True, timeout=5,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise Refusal("could not verify wallpaper state through Plasma D-Bus") from exc
        return proc.stdout

    def evaluate(self, script: str) -> Picture:
        return Picture.parse(self.call([*ADDRESS, script]))

    def read(self) -> Picture:
        return self.evaluate(READ + PRINT)

    def live_image(self) -> str:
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


def main() -> int:
    if sys.argv[1:] != ["--probe"]:
        print("usage: plasma_wallpaper.py --probe", file=sys.stderr)
        return 2
    try:
        state = Plasma(session_command()).read()
        print(json.dumps({"static_picture": state.plugin == PICTURE,
                          "explicit_image": bool(state.image)}))
        return 0
    except Refusal as exc:
        print(f"xplanet Plasma: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
