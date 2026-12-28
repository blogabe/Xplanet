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

# Transaction fixture coverage is separate from the native guest: these
# model actual IPC replies, not the visible wallpaper surface.
from contextlib import nullcontext
from gnome_wallpaper import cache_locked
from hyprland_wallpaper import Hyprland, HyprlandPicture
from managed_plasma import Session


class TransactionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.original = self.root / "original.png"
        self.original.touch()
        self.display = Display("Virtual-1", 1280, 800, 1, 0)
        self.backend = Hyprland.__new__(Hyprland)
        self.backend.ctl = "hyprctl"
        self.backend.shell = "omarchy-shell"
        self.backend.signature = "instance123"
        self.backend.fit = "contain"
        self.backend.backend = "hyprpaper"
        self.backend.plugin = "hyprpaper:contain"
        self.cache = self.root / "cache"
        self.fd = self.enterContext(cache_locked(self.cache, owner=b"test-hyprland\n"))
        self.now = self.original
        self.target = self.backend.target(self.display)
        self.enterContext(patch.object(self.backend, "display", return_value=self.display))
        self.enterContext(patch.object(self.backend, "read", side_effect=self.read))
        self.enterContext(patch("hyprland_wallpaper.command", side_effect=self.ipc))
        self.calls = []
        self.failure = False

    def read(self):
        return HyprlandPicture(self.backend.signature, self.target, self.backend.plugin, self.now.as_uri())

    def ipc(self, *argv):
        self.calls.append(argv)
        if self.backend.backend == "omarchy":
            self.now = Path(argv[-2])
        else:
            self.now = Path(argv[-1].split(", ")[1])
        if self.failure:
            raise Refusal("simulated ambiguous apply")
        return "ok"

    def session(self):
        return Session(self.backend, self.cache, self.fd, picture_type=HyprlandPicture,
                       picture_plugin=self.backend.plugin, label="Hyprland", route="desktop-hyprland")

    def test_hyprpaper_two_slots_restore_and_manual_change(self):
        session = self.session()
        original = session.open()
        a = session.publish(original, None, b"one")
        b = session.publish(original, a, b"two")
        self.assertNotEqual(a, b)
        self.assertEqual(self.calls[0][-1], f"Virtual-1, {self.cache/a}, contain")
        self.assertTrue(session.restore())
        self.assertEqual(self.now, self.original)
        original = session.open()
        a = session.publish(original, None, b"three")
        self.now = self.root / "manual.png"
        with self.assertRaisesRegex(Refusal, "selection changed"):
            session.publish(original, a, b"four")
        with self.assertRaisesRegex(Refusal, "outside Xplanet"):
            session.restore()
        self.assertEqual(self.now.name, "manual.png")

    def test_uncertain_write_has_restore_receipt(self):
        session = self.session()
        original = session.open()
        self.failure = True
        with self.assertRaisesRegex(Refusal, "ambiguous"):
            session.publish(original, None, b"one")
        self.failure = False
        self.assertTrue(session.restore())
        self.assertEqual(self.now, self.original)

    def test_omarchy_uses_native_switch_and_restores(self):
        self.backend.backend = "omarchy"
        self.backend.plugin = "omarchy"
        with patch("hyprland_wallpaper.omarchy_lock", side_effect=nullcontext):
            session = self.session()
            original = session.open()
            a = session.publish(original, None, b"one")
            self.assertEqual(self.calls[-1], ("omarchy-shell", "shell", "switchBackground", str(self.cache/a), ""))
            self.assertTrue(session.restore())
            self.assertEqual(self.now, self.original)

    def test_display_changed_before_update(self):
        session = self.session()
        original = session.open()
        self.target = "Virtual-1:1920x1080:1.0:0"
        with self.assertRaisesRegex(Refusal, "selection changed"):
            session.publish(original, None, b"one")
        self.assertEqual(self.calls, [])

    def test_comma_in_original_refused_before_any_write(self):
        self.original = self.root / "a,b.png"
        self.original.touch()
        self.now = self.original
        with self.assertRaisesRegex(Refusal, "commas"):
            self.session().open()
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
