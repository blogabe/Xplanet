import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from hyprland_wallpaper import Display, Refusal, hyprpaper_picture, omarchy_picture, static_path


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.image = self.root / "a picture.png"
        self.image.write_bytes(b"fixture")
        self.display = Display("Virtual-1", 1280, 800, 1, 0)
        self.link = self.root / ".local/state/omarchy/current/background"
        self.link.parent.mkdir(parents=True)
        self.link.symlink_to(self.image)

    def test_exact_display(self):
        data = dict(name="Virtual-1", width=1280, height=800, scale=1, transform=0)
        self.assertEqual(Display.parse(json.dumps([data])), self.display)
        for rows in ([], [data, data], [{**data, "disabled": True}],
                     [{**data, "mirrorOf": "eDP-1"}], [{**data, "width": True}],
                     [{**data, "name": "x,y"}]):
            with self.subTest(rows=rows), self.assertRaises(Refusal):
                Display.parse(json.dumps(rows))

    def test_static_paths_only(self):
        self.assertEqual(static_path(str(self.link)), self.image)
        for path in ("relative.png", str(self.root / "missing.png"), str(self.root),
                     str(self.image) + "\n"):
            with self.subTest(path=path), self.assertRaises(Refusal):
                static_path(path)

    def test_hyprpaper_live_owner(self):
        with patch("hyprland_wallpaper.command", return_value=f"Virtual-1: {self.image}"):
            self.assertEqual(hyprpaper_picture("hyprctl", self.display), self.image)
        for raw in (f"OTHER-1: {self.image}", f"Virtual-1: {self.image}\nOther-1: {self.image}", ""):
            with patch("hyprland_wallpaper.command", return_value=raw), self.assertRaises(Refusal):
                hyprpaper_picture("hyprctl", self.display)

    def test_omarchy_live_and_saved_agree(self):
        with patch("hyprland_wallpaper.command", side_effect=["ok", "ready", str(self.image)]):
            self.assertEqual(omarchy_picture("omarchy-shell", self.root), self.image)
        other = self.root / "other.jpg"
        other.touch()
        with patch("hyprland_wallpaper.command", side_effect=["ok", "ready", str(other)]), self.assertRaises(Refusal):
            omarchy_picture("omarchy-shell", self.root)
        with patch("hyprland_wallpaper.command", side_effect=["ok", "pending"]), self.assertRaises(Refusal):
            omarchy_picture("omarchy-shell", self.root)


if __name__ == "__main__":
    unittest.main()
