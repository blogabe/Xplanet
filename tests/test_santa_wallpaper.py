from datetime import timedelta
import tomllib
from pathlib import Path
import shutil
import tempfile
import unittest

from totalmarker.santa_replay import ROUTE, season_window
from totalmarker.config import load
from totalmarker.paths import RootFS
from totalmarker.santa_wallpaper import enabled, frame_args

PROJECT = Path(__file__).resolve().parents[1]
SCENE = '''schema_version = 1
[target]
body = "earth"
[maps]
solid_rgb = [32, 42, 52]
[layers]
markers = ["existing.txt"]
'''


START, END = season_window(2026)


class SantaWallpaperTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        route = self.root / ROUTE
        route.parent.mkdir(parents=True)
        shutil.copyfile(PROJECT / ROUTE, route)
        self.settings = self.root / "config/totalmarker.toml"
        self.settings.write_text("[santa]\nenabled = true\n")
        self.scene = self.root / "scene.toml"
        self.scene.write_text(SCENE)
        self.args = ["--frame-pipe", "512x512", "--scene", str(self.scene),
                     "--project-root", str(self.root), "--live"]

    def test_off_and_both_ends(self):
        for now in (START - timedelta(seconds=1), END):
            with frame_args(self.args, self.root, now) as adjusted:
                self.assertIs(adjusted, self.args)
        self.settings.write_text("[santa]\nenabled = false\n")
        with frame_args(self.args, self.root, START) as adjusted:
            self.assertIs(adjusted, self.args)
        self.assertFalse((self.root / ".state").exists())

    def test_current_toggle_does_not_enable_the_historical_feed(self):
        settings = load(RootFS(self.root), "config/totalmarker.toml")
        self.assertTrue(enabled(self.root))
        self.assertFalse(settings.santa.enabled)

    def test_old_desktop_name_is_still_supported(self):
        self.settings.write_text("[santa_replay]\nenabled = true\n")
        with frame_args(self.args, self.root, START) as adjusted:
            self.assertNotEqual(adjusted, self.args)

    def test_current_toggle_takes_precedence_over_the_old_name(self):
        self.settings.write_text("[santa]\nenabled = false\n[santa_replay]\nenabled = true\n")
        self.assertFalse(enabled(self.root))

    def test_historical_santa_feed_keeps_its_own_settings(self):
        self.settings.write_text("[santa]\nenabled = true\nfreshness_seconds = 3600\n")
        settings = load(RootFS(self.root), "config/totalmarker.toml")
        self.assertTrue(settings.santa.enabled)
        self.assertFalse(enabled(self.root))

    def test_current_toggle_requires_a_boolean(self):
        self.settings.write_text('[santa]\nenabled = "yes"\n')
        with self.assertRaisesRegex(ValueError, "santa.enabled"):
            enabled(self.root)

    def test_existing_scene_and_motion(self):
        seen = []
        for now in (START, START + timedelta(hours=5), END - timedelta(seconds=1)):
            with frame_args(self.args, self.root, now) as adjusted:
                scene = Path(adjusted[3])
                data = tomllib.loads(scene.read_text())
                marker, arc = (scene.parent / name for name in ("santa-marker.txt", "santa-trail.txt"))
                self.assertEqual(data["maps"]["solid_rgb"], [32, 42, 52])
                self.assertEqual(data["layers"]["markers"],
                                 ["existing.txt", marker.relative_to(self.root).as_posix()])
                self.assertEqual(data["layers"]["arcs"], [arc.relative_to(self.root).as_posix()])
                seen.append((marker.read_text(), len(arc.read_text().splitlines())))
            self.assertFalse(scene.exists())
        self.assertEqual(self.scene.read_text(), SCENE)
        self.assertEqual(len({marker for marker, _ in seen}), 3)
        self.assertEqual(seen[0][1], 0)
        self.assertLess(seen[1][1], seen[2][1])

    def test_next_year_desktop_window_keeps_the_scene_and_clears_the_overlay(self):
        start, end = season_window(2027)
        for now in (start - timedelta(seconds=1), end):
            with frame_args(self.args, self.root, now) as adjusted:
                self.assertIs(adjusted, self.args)
        seen = []
        for now in (start, end - timedelta(seconds=1)):
            with frame_args(self.args, self.root, now) as adjusted:
                derived = Path(adjusted[3])
                seen.append((derived.parent / "santa-marker.txt").read_bytes())
            self.assertFalse(derived.exists())
        self.assertNotEqual(*seen)
        self.assertEqual(self.scene.read_text(), SCENE)

    def test_non_earth_unchanged(self):
        self.scene.write_text(SCENE.replace('"earth"', '"mars"'))
        with frame_args(self.args, self.root, START) as adjusted:
            self.assertIs(adjusted, self.args)

    def test_stock_project_is_not_changed(self):
        stock = self.root / "renderer-stock"
        (stock / "images").mkdir(parents=True)
        (stock / "images/earth.jpg").write_bytes(b"map")
        (stock / "rgb.txt").write_bytes(b"palette")
        scene = stock / "default.scene.toml"
        scene.write_text('palette = "rgb.txt"\n[maps]\nday = "images/earth.jpg"\n')
        args = self.args[:3] + [str(scene), "--project-root", str(stock)]
        with frame_args(args, self.root, START) as adjusted:
            copy = Path(adjusted[5])
            self.assertNotEqual(stock, copy)
            self.assertEqual((copy / "images/earth.jpg").read_bytes(), b"map")
        self.assertFalse(copy.exists())
        self.assertFalse((stock / ".state").exists())
