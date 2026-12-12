"""Opt-in finite Lambert pixel check for the meteor draft; no live setup."""
import argparse
from dataclasses import replace
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from totalmarker.features import meteor
from totalmarker.config import load
from totalmarker.paths import RootFS

from .native_renderer_cwd import solid_png
from .native_renderer_overlays import pixels
from .test_meteor_draft import PEAK


def verify(renderer, *, missing_overlay=False, font=None):
    if not renderer.is_absolute() or not renderer.is_file() or not os.access(renderer, os.X_OK):
        raise ValueError("renderer must be an absolute executable file")
    with TemporaryDirectory(prefix="xplanet-native-meteor-", dir="/tmp") as directory:
        root = Path(directory).resolve()
        for name in ("home", "scratch"):
            (root / name).mkdir()
        (root / "day.png").write_bytes(solid_png((30, 37, 47)))
        if font is not None:
            (root / "fonts").mkdir()
            (root / "fonts/FreeMonoBold.ttf").write_bytes(font.read_bytes())
        env = {"PATH": "/usr/bin:/bin", "HOME": str(root / "home"),
               "TMPDIR": str(root / "scratch"), "LC_ALL": "C"}
        config = root / "scene.toml"
        base = '''schema_version = 1
[target]
body = "earth"
[camera]
projection = "lambert"
latitude_deg = 24
longitude_deg = -100
[clock]
utc = "2026-12-14T07:00:00Z"
[maps]
day = "day.png"
[lighting]
twilight_deg = 12
night_shade_percent = 28
[output]
width = 960
height = 680
[layers]
star_frequency = 0
'''

        def call(*args):
            run = subprocess.run([str(renderer), *args], cwd=root, env=env,
                                 capture_output=True, text=True, timeout=30)
            if run.returncode:
                raise RuntimeError(run.stderr or run.stdout)

        def frame(name, *layers):
            config.write_text(base + "\n".join(layers) + "\n", encoding="utf-8")
            call("--validate", "--scene", config.name)
            output = root / f"{name}.png"
            call("--scene", config.name, "--output", output.name)
            return pixels(output)

        fs = RootFS(root)
        settings = load(fs)
        enabled = replace(settings, meteor=replace(settings.meteor, enabled=True))
        off = frame("baseline")
        arc_line = f'arcs = ["{meteor.ARC}"]'
        marker_line = f'markers = ["{meteor.MARKER}"]'
        if missing_overlay:
            assert frame("first-run", arc_line, marker_line) == off
        assert meteor.refresh(fs, enabled, scene_time=PEAK).outcome == "changed"
        arc_only = frame("arc", arc_line)
        on = frame("active", arc_line, f'markers = ["{meteor.MARKER}"]')
        arc_px = sum(a != b for a, b in zip(off[2], arc_only[2], strict=True))
        label_px = sum(a != b for a, b in zip(arc_only[2], on[2], strict=True))
        assert arc_px > 25 and label_px > 25, (arc_px, label_px)
        assert meteor.refresh(fs, settings, scene_time=PEAK).outcome == "removed"
        assert fs.read(meteor.MARKER) is None and fs.read(meteor.ARC) is None
        if missing_overlay:
            assert frame("off-again", arc_line, f'markers = ["{meteor.MARKER}"]') == off
        else:
            assert frame("off-again") == off
        print(f"Lambert 960x680: {arc_px} arc pixels; {label_px} additional marker/label pixels; disabled equals baseline")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("renderer", type=Path)
    parser.add_argument("--missing-overlay", action="store_true",
                        help="Require the coordinated renderer to validate absent configured overlays")
    parser.add_argument("--font", type=Path,
                        help="FreeMonoBold font if the scratch renderer has no bundled share directory")
    args = parser.parse_args()
    verify(args.renderer, missing_overlay=args.missing_overlay, font=args.font)
