import io
import json
from contextlib import redirect_stdout, redirect_stderr, nullcontext
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import desktop_wayland as cli
from plasma_wallpaper import OWNER, PICTURE, Picture, PlasmaSession
from test_managed_plasma import Backend
from wayland_session import Refusal


class DetectionTests(unittest.TestCase):
    def test_detect_only_explicit_desktop(self):
        for token, name in (("KDE", "plasma"), ("ubuntu:GNOME", "gnome"),
                            ("Hyprland", "hyprland"), ("Omarchy:Hyprland", "hyprland"),
                            ("sway", "sway"), ("niri", "niri")):
            with patch.dict("os.environ", {"XDG_CURRENT_DESKTOP": token}):
                self.assertEqual(cli.desktop_name(), name)
        for token in ("", "KDE:GNOME", "labwc", "COSMIC", "Wayfire"):
            with patch.dict("os.environ", {"XDG_CURRENT_DESKTOP": token}):
                with self.assertRaises(Refusal):
                    cli.desktop_name()

    def test_probe_never_locks_or_writes(self):
        fixture = {"backend": "omarchy", "display": "one"}
        out = io.StringIO()
        with patch("desktop_wayland.select", return_value=("wayland-1", "hyprland", None, None, None)), \
                patch("desktop_wayland.probe", return_value=fixture), \
                patch("desktop_wayland.session_lock") as lock, \
                patch("desktop_wayland.cache_locked") as cache, redirect_stdout(out):
            self.assertEqual(cli.main(["probe"]), 0)
        self.assertEqual(json.loads(out.getvalue()), fixture)
        lock.assert_not_called()
        cache.assert_not_called()

    def test_refusal_no_fallback(self):
        with patch("desktop_wayland.select", side_effect=Refusal("not ready")), redirect_stderr(io.StringIO()) as out:
            self.assertEqual(cli.main(["probe"]), 1)
        self.assertIn("not ready", out.getvalue())

    def test_existing_plasma_receipt_restores_through_new_route(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        cache = root / "cache"
        backend = Backend()
        original = backend.now
        # Exact pre-refactor owner marker, target binding, and receipt bytes.
        cache.mkdir(mode=0o700)
        files = {
            ".xplanet-cache": b"xplanet-plasma-managed-v1\n",
            "target.json": json.dumps([original.activity, original.desktop]).encode(),
            "restore.json": json.dumps({"original": {"activity": original.activity,
                "desktop": original.desktop, "plugin": PICTURE, "image": original.image},
                "current": "frame-a.png", "pending": None}).encode(),
            "frame-a.png": b"old frame",
        }
        for name, data in files.items():
            path = cache / name
            path.write_bytes(data)
            path.chmod(0o600)
        backend.now = Picture(original.activity, original.desktop, PICTURE, (cache / "frame-a.png").as_uri())
        with patch("desktop_wayland.select", return_value=("wayland-1", "plasma", backend, PlasmaSession, OWNER)), \
                patch("desktop_wayland.session_lock", return_value=nullcontext()):
            self.assertEqual(cli.main(["restore", "--cache", str(cache)]), 0)
        self.assertEqual(backend.now, original)
        self.assertFalse((cache / "restore.json").exists())


if __name__ == "__main__":
    unittest.main()
