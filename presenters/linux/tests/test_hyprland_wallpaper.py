import json
import io
from contextlib import redirect_stdout, redirect_stderr
import socket
from contextlib import nullcontext
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from gnome_wallpaper import cache_locked
from hyprland_wallpaper import (Display, Hyprland, HyprlandPicture, Refusal, check_instance,
                                hyprpaper_picture, omarchy_picture, session_lock, static_path)
from managed_hyprland import main as launcher_main
from managed_plasma import Session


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
        with patch("hyprland_wallpaper.command", side_effect=["ok", "true", "ready", str(self.image)]):
            self.assertEqual(omarchy_picture("omarchy-shell", self.root), self.image)
        other = self.root / "other.jpg"
        other.touch()
        with patch("hyprland_wallpaper.command", side_effect=["ok", "true", "ready", str(other)]), self.assertRaises(Refusal):
            omarchy_picture("omarchy-shell", self.root)
        with patch("hyprland_wallpaper.command", side_effect=["ok", "true", "pending"]), self.assertRaises(Refusal):
            omarchy_picture("omarchy-shell", self.root)

    def test_shell_ping_is_not_desktop_readiness(self):
        with patch("hyprland_wallpaper.command", side_effect=["ok", "false"]), self.assertRaisesRegex(Refusal, "not ready"):
            omarchy_picture("omarchy-shell", self.root)

    def test_socket_and_instance_must_match(self):
        # Short canonical path works even on Darwin's bounded UNIX socket paths.
        root = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp", prefix="xp-h-"))).resolve()
        ipc = root / "hypr" / "instance"
        ipc.mkdir(parents=True)
        for path in (root / "wayland-1", ipc / ".socket.sock"):
            sock = self.enterContext(socket.socket(socket.AF_UNIX))
            sock.bind(str(path))
        with patch("hyprland_wallpaper.runtime_dir", return_value=root):
            row = {"instance": "instance", "wl_socket": "wayland-1"}
            with patch("hyprland_wallpaper.command", return_value=json.dumps([row])):
                check_instance("hyprctl", "instance", "wayland-1")
                with self.assertRaises(Refusal):
                    check_instance("hyprctl", "instance", "wayland-2")
            for rows in ([{**row, "wl_socket": "wayland-2"}], [row, row], {}):
                with patch("hyprland_wallpaper.command", return_value=json.dumps(rows)), self.assertRaises(Refusal):
                    check_instance("hyprctl", "instance", "wayland-1")

    def test_instance_lock_prevents_different_cache_owners(self):
        with patch("hyprland_wallpaper.runtime_dir", return_value=self.root):
            with session_lock("instance"):
                with self.assertRaisesRegex(Refusal, "another Xplanet"):
                    with session_lock("instance"):
                        self.fail("second owner acquired the lock")
                with session_lock("another"):
                    pass
            with session_lock("instance"):
                pass

    def test_public_probe_command_never_locks_or_writes(self):
        output = io.StringIO()
        fixture = {"backend": "omarchy", "static_picture": True}
        with patch("sys.argv", ["desktop-hyprland", "probe", "--backend", "omarchy"]), \
                patch("managed_hyprland.probe", return_value=fixture), \
                patch("managed_hyprland.session_lock") as lock, \
                patch("managed_hyprland.cache_locked") as cache, redirect_stdout(output):
            self.assertEqual(launcher_main(), 0)
        self.assertEqual(json.loads(output.getvalue()), fixture)
        lock.assert_not_called()
        cache.assert_not_called()

    def test_public_probe_refusal_nonzero(self):
        output = io.StringIO()
        with patch("sys.argv", ["desktop-hyprland", "probe", "--backend", "omarchy"]), \
                patch("managed_hyprland.probe", side_effect=Refusal("not ready")), redirect_stderr(output):
            self.assertEqual(launcher_main(), 1)
        self.assertIn("not ready", output.getvalue())

# Transaction fixture coverage is separate from the native guest: these
# model actual IPC replies, not the visible wallpaper surface.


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
                       picture_plugin=self.backend.plugin, label="Hyprland", route="desktop-hyprland",
                       retain_pending=self.backend.backend == "omarchy")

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

    def test_omarchy_unconfirmed_queued_switch_keeps_receipt(self):
        self.backend.backend = "omarchy"
        self.backend.plugin = "omarchy"
        with patch("hyprland_wallpaper.omarchy_lock", side_effect=nullcontext):
            session = self.session()
            original = session.open()
            # Native request may be queued even though the live link still names the original.
            with patch("hyprland_wallpaper.command", side_effect=Refusal("ambiguous")):
                with self.assertRaisesRegex(Refusal, "ambiguous"):
                    session.publish(original, None, b"one")
            with self.assertRaisesRegex(Refusal, "unconfirmed"):
                session.restore(automatic=True)
            with self.assertRaisesRegex(Refusal, "unconfirmed"):
                session.restore()
            self.assertIsNotNone(session.receipt())
            self.assertTrue((self.cache / "frame-a.png").exists())
            # Only once the queued image is verified live may explicit restore proceed.
            self.now = self.cache / "frame-a.png"
            self.assertTrue(session.restore())
            self.assertEqual(self.now, self.original)

    def test_oversize_target_refused_without_receipt(self):
        self.backend.signature = "x" * 128
        self.target = "y" * 128 + ":1280x800:1.0:0"
        session = self.session()
        with self.assertRaisesRegex(Refusal, "receipt bounds"):
            session.open()
        self.assertFalse((self.cache / "target.json").exists())
        self.assertIsNone(session.receipt())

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
