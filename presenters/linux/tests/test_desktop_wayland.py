import io
import os
import json
from contextlib import redirect_stdout, redirect_stderr, nullcontext
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

import desktop_wayland as cli
from plasma_wallpaper import OWNER, PICTURE, Picture, PlasmaSession
from test_managed_plasma import Backend
from wayland_session import Refusal, CacheSession, cache_locked
from test_gnome_wallpaper import Mock as GnomeMock, frame
import gnome_wallpaper as gnome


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
        # Real probe dispatch and real validation, with only external desktop
        # service responses represented by stand-ins.
        plasma = Backend()
        plasma.geometry = lambda: [0, 0, 1920, 1080]
        gnome_backend = GnomeMock()
        hyprland = Mock(backend="omarchy")
        hyprland.display.return_value = cli.hyprland.Display("DP-1", 1920, 1080, 1, 0)
        hyprland.read.return_value = Mock()
        layer = Mock()
        layer.display.return_value = cli.layer.Output("DP-1", 1920, 1080, 1, "normal")
        rows = (("plasma", plasma, "plasma"), ("gnome", gnome_backend, "gnome"),
                ("hyprland", hyprland, "omarchy"), ("sway", layer, "swaybg"),
                ("niri", layer, "swaybg"))
        for desktop, backend, name in rows:
            out = io.StringIO()
            with self.subTest(desktop=desktop), \
                    patch("desktop_wayland.select", return_value=("wayland-1", desktop, backend, None, None)), \
                    patch("desktop_wayland.session_lock") as lock, \
                    patch("desktop_wayland.cache_locked") as cache, redirect_stdout(out):
                self.assertEqual(cli.main(["probe"]), 0)
                data = json.loads(out.getvalue())
                self.assertEqual(data["desktop"], desktop)
                self.assertEqual(data["backend"], name)
                self.assertTrue(data["display"])
                lock.assert_not_called()
                cache.assert_not_called()
        hyprland.check_original.assert_called_once_with(hyprland.read.return_value)
        layer.require_swaybg.assert_called()
        self.assertEqual(plasma.now.image, "")
        self.assertEqual(gnome_backend.users, [None, "file:///old-dark"])

    def test_probe_refusals_do_not_acquire_locks(self):
        plasma = Backend()
        plasma.now = Picture(plasma.now.activity, plasma.now.desktop, "slideshow", "")
        gnome_backend = GnomeMock()
        gnome_backend.writable = [False, True]
        hyprland = Mock(backend="hyprpaper")
        hyprland.display.return_value = cli.hyprland.Display("DP-1", 1920, 1080, 1, 0)
        hyprland.check_original.side_effect = Refusal("static wallpaper required")
        layer_backend = cli.layer.LayerBackend.__new__(cli.layer.LayerBackend)
        layer_backend.swaybg = None
        layer_backend.display = lambda: cli.layer.Output("DP-1", 1920, 1080, 1, "normal")
        for desktop, backend, message in (
                ("plasma", plasma, "restorable static Plasma"),
                ("gnome", gnome_backend, "settings are locked"),
                ("hyprland", hyprland, "static wallpaper required"),
                ("sway", layer_backend, "swaybg is required")):
            with self.subTest(desktop=desktop), \
                    patch("desktop_wayland.select", return_value=("wayland-1", desktop, backend, None, None)), \
                    patch("desktop_wayland.session_lock") as lock, \
                    patch("desktop_wayland.cache_locked") as cache, redirect_stderr(io.StringIO()) as out:
                self.assertEqual(cli.main(["probe"]), 1)
                self.assertIn(message, out.getvalue())
                lock.assert_not_called()
                cache.assert_not_called()

    def test_refusal_no_fallback(self):
        with patch("desktop_wayland.select", side_effect=Refusal("not ready")), redirect_stderr(io.StringIO()) as out:
            self.assertEqual(cli.main(["probe"]), 1)
        self.assertIn("not ready", out.getvalue())

    def test_real_route_recovers_gnome_after_hotplug(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        cache = root / "cache"
        backend = GnomeMock()
        with cache_locked(cache, owner=gnome.OWNER) as fd:
            s = gnome.GnomeSession(backend, cache, fd)
            s.publish(s.open(), None, frame(1))
        backend.display = None
        with patch("desktop_wayland.wayland_socket", return_value="wayland-1"), \
                patch("desktop_wayland.desktop_name", return_value="gnome"), \
                patch("desktop_wayland.gnome.require_session"), \
                patch("desktop_wayland.gnome.GnomeBackend", return_value=backend), \
                patch("wayland_session.runtime_dir", return_value=root):
            self.assertEqual(cli.main(["restore", "--cache", str(cache)]), 0)
        self.assertEqual(backend.users, [None, "file:///old-dark"])
        self.assertFalse((cache / gnome.FRAME).exists())

    def competing_runs(self, desktop, sockets):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        first, second = root / "first", root / "second"
        def args(cache):
            return ["run", "--cache", str(cache), "--renderer", "/unused",
                    "--scene", "/unused", "--project-root", "/unused"]
        backend = GnomeMock() if desktop == "gnome" else Backend()
        session_type, owner = ((gnome.GnomeSession, gnome.OWNER) if desktop == "gnome"
                               else (PlasmaSession, OWNER))
        selection = [(sock, desktop, backend, session_type, owner) for sock in sockets]
        def attempt_second(parsed, _session):
            self.assertEqual(parsed.cache, first, "competing invocation reached the wallpaper session")
            with redirect_stderr(io.StringIO()) as out:
                self.assertEqual(cli.main(args(second)), 1)
            self.assertIn("another Xplanet session owns", out.getvalue())
            self.assertFalse(second.exists())
        with patch("desktop_wayland.select", side_effect=selection), \
                patch("desktop_wayland.foreground", side_effect=attempt_second) as foreground, \
                patch("wayland_session.runtime_dir", return_value=root):
            self.assertEqual(cli.main(args(first)), 0)
        foreground.assert_called_once()
        self.assertTrue(first.exists())

    def test_display_lock_blocks_second_different_cache(self):
        self.competing_runs("plasma", ["wayland-1", "wayland-1"])

    def test_gnome_settings_lock_blocks_second_display_session(self):
        self.competing_runs("gnome", ["wayland-1", "wayland-2"])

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


class CacheSafetyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.cache = self.root / "cache"

    def test_competing_invocation_cannot_acquire_existing_cache_lock(self):
        with cache_locked(self.cache, owner=OWNER):
            with self.assertRaisesRegex(Refusal, "another presenter invocation holds the cache lock"):
                with cache_locked(self.cache, owner=OWNER):
                    self.fail("competing invocation opened the locked cache")
        with cache_locked(self.cache, owner=OWNER):
            pass

    def test_cleanup_refuses_unsafe_entries_without_deleting_them(self):
        target = self.root / "original.png"
        target.write_bytes(b"untouched")
        target.chmod(0o600)
        with cache_locked(self.cache, owner=OWNER) as fd:
            session = CacheSession(None, self.cache, fd, label="test")
            for kind in ("symlink", "hardlink", "public", "directory"):
                path = self.cache / kind
                if kind == "symlink":
                    path.symlink_to(target)
                elif kind == "hardlink":
                    os.link(target, path)
                elif kind == "public":
                    path.write_bytes(b"external")
                    path.chmod(0o644)
                else:
                    path.mkdir()
                with self.subTest(kind=kind), self.assertRaisesRegex(Refusal, "unsafe file"):
                    session.remove(kind)
                self.assertTrue(path.exists() or path.is_symlink())
                self.assertEqual(target.read_bytes(), b"untouched")
            safe = self.cache / "owned"
            safe.write_bytes(b"own")
            safe.chmod(0o600)
            session.remove("owned")
            self.assertFalse(safe.exists())



if __name__ == "__main__":
    unittest.main()
