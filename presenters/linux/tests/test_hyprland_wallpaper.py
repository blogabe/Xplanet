import json
import io
from contextlib import redirect_stdout, redirect_stderr
import socket
import os
import struct
import zlib
import hashlib
from argparse import Namespace
from types import SimpleNamespace
from contextlib import nullcontext
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wayland_session import cache_locked
from hyprland_wallpaper import (Display, Hyprland, HyprlandPicture, Refusal, check_instance,
                                hyprpaper_picture, omarchy_picture, session_lock, static_path, choose_backend, session)
from hyprland_wallpaper import HyprlandSession
from wayland_session import RenderFailure, run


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
        video = self.root / "moving.mp4"
        video.write_bytes(b"existing video fixture")
        for path in ("relative.png", str(video), str(self.root / "missing.png"), str(self.root),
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
        with patch("wayland_session.runtime_dir", return_value=self.root):
            with session_lock("instance"):
                with self.assertRaisesRegex(Refusal, "another Xplanet"):
                    with session_lock("instance"):
                        self.fail("second owner acquired the lock")
                with session_lock("another"):
                    pass
            with session_lock("instance"):
                pass

# Transaction fixture coverage is separate from the native guest: these
# model actual IPC replies, not the visible wallpaper surface.


def png(value, *, filtered=False, compression=6):
    def chunk(kind, payload):
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))
    row = bytes([1, value, value, value, 0, 0, 0]) if filtered else bytes([0] + [value] * 6)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(row, compression)) + chunk(b"IEND", b""))


def frame_name(data):
    return "frame-" + hashlib.sha256(data).hexdigest() + ".png"


class TransactionTestsMixin:
    backend_name = "hyprpaper"

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.original = self.root / "original.png"
        self.original.write_bytes(png(0))
        self.display = Display("Virtual-1", 1280, 800, 1, 0)
        self.backend = Hyprland.__new__(Hyprland)
        self.backend.ctl = "hyprctl"
        self.backend.shell = "omarchy-shell"
        self.backend.signature = "instance123"
        self.backend.fit_requested = "contain"
        self.backend.fit = "contain"
        self.backend.backend = self.backend_name
        self.backend.plugin = "omarchy" if self.backend_name == "omarchy" else "hyprpaper:contain"
        self.cache = self.root / "cache"
        self.fd = self.enterContext(cache_locked(self.cache, owner=b"test-hyprland\n"))
        self.now = self.original
        self.target = self.backend.target(self.display)
        self.enterContext(patch.object(self.backend, "display", return_value=self.display))
        self.enterContext(patch.object(self.backend, "read", side_effect=self.read))
        self.previous_gone = self.enterContext(patch.object(self.backend, "previous_instance_gone", return_value=True))
        self.enterContext(patch("hyprland_wallpaper.command", side_effect=self.ipc))
        self.enterContext(patch("hyprland_wallpaper.omarchy_lock", side_effect=nullcontext))
        self.calls = []
        self.failure = False
        self.late = None
        self.theme = "a" * 64 if self.backend_name == "omarchy" else None

    def read(self):
        if self.late:
            count, path = self.late
            self.late = (count - 1, path) if count > 1 else None
            if count == 1:
                self.now = path
        return HyprlandPicture(self.backend.signature, self.target, self.backend.plugin, self.now.as_uri(), self.theme)

    def ipc(self, *argv):
        self.calls.append(argv)
        path = Path(argv[-2]) if self.backend.backend == "omarchy" else Path(argv[-1].split(", ")[1])
        self.now = path
        if self.failure:
            raise Refusal("simulated ambiguous apply")
        return "ok" if self.backend.backend == "omarchy" else ""

    def managed(self):
        return HyprlandSession(self.backend, self.cache, self.fd)

    def test_invalid_receipt_refuses_without_changing_wallpaper(self):
        managed = self.managed()
        original = managed.open()
        name = managed.publish(original, None, png(7))
        receipt = self.cache / "restore.json"
        valid = json.loads(receipt.read_text())
        for corrupt in ({**valid, "current": "../unrelated.png"},
                        {**valid, "pending": name},
                        {**valid, "attempted": True},
                        {**valid, "original": {**valid["original"], "image": (self.cache / name).as_uri()}}):
            with self.subTest(corrupt=corrupt):
                raw = json.dumps(corrupt).encode()
                receipt.write_bytes(raw)
                before = self.now
                with self.assertRaisesRegex(Refusal, "invalid Hyprland restore receipt"):
                    managed.restore(explicit=True)
                self.assertEqual(self.now, before)
                self.assertEqual(receipt.read_bytes(), raw)
                self.assertEqual((self.cache / name).read_bytes(), png(7))
        receipt.write_text(json.dumps(valid))
        self.assertTrue(managed.restore(explicit=True))

    def test_open_refuses_prior_receipt_and_managed_image_without_receipt(self):
        managed = self.managed()
        original = managed.open()
        name = managed.publish(original, None, png(1))
        receipt = self.cache / "restore.json"
        raw = receipt.read_bytes()
        with self.assertRaisesRegex(Refusal, "prior session"):
            managed.open()
        self.assertEqual(receipt.read_bytes(), raw)
        receipt.unlink()
        with self.assertRaisesRegex(Refusal, "managed cache frame"):
            managed.open()
        self.assertEqual(self.now, self.cache / name)
        self.assertEqual((self.cache / name).read_bytes(), png(1))

    def test_immutable_frames_dedupe_and_clean_restore(self):
        managed = self.managed()
        original = managed.open()
        a = managed.publish(original, None, png(1))
        self.assertEqual(a, frame_name(png(1)))
        # Identical file bytes need no native selection or rewrite.
        self.assertEqual(managed.publish(original, a, png(1)), a)
        self.assertEqual(len(self.calls), 1)
        b = managed.publish(original, a, png(2))
        c = managed.publish(original, b, png(3))
        self.assertEqual(len({a, b, c}), 3)
        self.assertFalse((self.cache / a).exists())
        self.assertTrue((self.cache / b).exists())
        self.assertTrue((self.cache / c).exists())
        self.assertTrue(managed.restore())
        self.assertEqual(self.now, self.original)
        self.assertEqual(managed.frames(), [])
        self.assertIsNone(managed.receipt())
        self.assertTrue(self.original.is_file())

    def test_manual_change_left_alone_and_cache_reusable(self):
        managed = self.managed()
        original = managed.open()
        a = managed.publish(original, None, png(1))
        manual = self.root / "manual.png"
        manual.write_bytes(png(9))
        self.now = manual
        with self.assertRaisesRegex(Refusal, "selection changed"):
            managed.publish(original, a, png(2))
        self.assertTrue(managed.restore())
        self.assertEqual(self.now, manual)
        self.assertEqual(managed.frames(), [])
        self.assertIsNone(managed.receipt())
        self.assertEqual(managed.open().image, manual.as_uri())

    def test_crash_before_and_after_ipc(self):
        managed = self.managed()
        original = managed.open()
        name = frame_name(png(1))
        # Crash with durable prepared intent but no IPC attempt.
        from wayland_session import new_file
        new_file(self.fd, name, png(1))
        managed.save(original, None, name)
        self.assertTrue(managed.restore(explicit=True))
        self.assertEqual(self.calls, [])
        self.assertEqual(managed.frames(), [])
        original = managed.open()
        self.failure = True
        with self.assertRaisesRegex(Refusal, "ambiguous"):
            managed.publish(original, None, png(2))
        self.failure = False
        self.assertTrue(managed.restore(explicit=True))
        self.assertEqual(self.now, self.original)
        self.assertEqual(managed.frames(), [])

    def test_differently_encoded_equal_pixels_refresh_harmlessly(self):
        managed = self.managed()
        original = managed.open()
        a = managed.publish(original, None, png(1))
        b = managed.publish(original, a, png(1, filtered=True, compression=1))
        self.assertNotEqual(a, b)
        self.assertEqual(len(self.calls), 2)
        self.assertTrue(managed.restore())

    def test_explicit_recovery_after_login_same_display(self):
        managed = self.managed()
        original = managed.open()
        managed.publish(original, None, png(1))
        self.backend.signature = "new-session"
        with self.assertRaisesRegex(Refusal, "compositor changed"):
            managed.restore()
        self.assertTrue(managed.restore(explicit=True))
        self.previous_gone.assert_called_once_with("instance123")
        self.assertEqual(self.now, self.original)
        self.assertEqual(managed.frames(), [])

    def test_display_changed_before_update(self):
        managed = self.managed()
        original = managed.open()
        self.target = "Virtual-1:1920x1080:1.0:0"
        with self.assertRaisesRegex(Refusal, "selection changed"):
            managed.publish(original, None, png(1))
        self.assertEqual(self.calls, [])

    def test_initial_and_later_render_failure(self):
        managed = self.managed()
        with patch("wayland_session.render", side_effect=RenderFailure), patch("wayland_session.log_identity"):
            with self.assertRaisesRegex(Refusal, "initial render failed"):
                run(Namespace(interval=1), managed, lambda: False)
        self.assertEqual(self.now, self.original)
        self.assertEqual(self.calls, [])
        stopped = False
        def fail(*_):
            nonlocal stopped
            self.assertEqual(self.now, self.cache / frame_name(png(1)))
            stopped = True
            raise RenderFailure
        with patch("wayland_session.render", return_value=png(1)) as renderer, patch("wayland_session.log_identity"):
            values = iter([0, 0, 1, 2])
            clock = SimpleNamespace(monotonic=lambda: next(values),
                                    sleep=lambda _: setattr(renderer, "side_effect", fail))
            with patch("wayland_session.time", clock):
                # Omarchy's separate settling calls use time too; stub only the bounded readiness witness here.
                with patch.object(self.backend, "settled", side_effect=lambda **_: self.read()):
                    run(Namespace(interval=1), managed, lambda: stopped)
        self.assertEqual(self.now, self.original)


class HyprpaperTests(TransactionTestsMixin, unittest.TestCase):
    def test_comma_in_original_refused_before_any_write(self):
        self.original = self.root / "a,b.png"
        self.original.touch()
        self.now = self.original
        with self.assertRaisesRegex(Refusal, "commas"):
            self.managed().open()
        self.assertEqual(self.calls, [])

    def test_empty_success_still_requires_readback(self):
        managed = self.managed()
        original = managed.open()
        # A command can exit successfully without selecting the candidate.
        with patch("hyprland_wallpaper.command", return_value=""):
            with self.assertRaisesRegex(Refusal, "did not confirm"):
                managed.publish(original, None, png(1))
        self.assertEqual(self.now, self.original)
        self.assertTrue(managed.restore(explicit=True))
        self.assertEqual(managed.frames(), [])

    def test_restore_fit_is_saved_and_reused(self):
        for fit in ("cover", "contain", "tile"):
            with self.subTest(fit=fit):
                self.backend.fit_requested = None
                self.backend.fit, self.backend.plugin = fit, f"hyprpaper:{fit}"
                managed = self.managed()
                original = managed.open()
                a = managed.publish(original, None, png(1))
                self.assertEqual(self.calls[-1][-1], f"Virtual-1, {self.cache/a}, {fit}")
                self.backend.fit, self.backend.plugin = "cover", "hyprpaper:cover"
                self.assertTrue(managed.restore(explicit=True))
                self.assertEqual(self.calls[-1][-1], f"Virtual-1, {self.original}, {fit}")


class OmarchyTests(TransactionTestsMixin, unittest.TestCase):
    backend_name = "omarchy"

    def test_theme_change_with_same_image_does_not_restore_or_delete_live(self):
        managed = self.managed()
        original = managed.open()
        name = managed.publish(original, None, png(1))
        self.theme = "b" * 64
        with self.assertRaisesRegex(Refusal, "selection changed"):
            managed.publish(original, name, png(2))
        self.assertTrue(managed.restore())
        self.assertEqual(self.now, self.cache / name)
        self.assertTrue(self.now.is_file())
        self.assertIsNone(managed.receipt())
        # User chooses a new unmanaged image before the next start.
        self.now = self.original
        self.assertEqual(managed.open().image, self.original.as_uri())
        self.assertEqual(managed.frames(), [])

    def test_late_selection_is_confirmed(self):
        managed = self.managed()
        original = managed.open()
        def delayed(*argv):
            self.calls.append(argv)
            self.late = (3, Path(argv[-2]))
            return "ok"
        with patch("hyprland_wallpaper.command", side_effect=delayed):
            a = managed.publish(original, None, png(1))
        self.assertEqual(self.now, self.cache / a)
        self.assertEqual(self.calls[-1], ("omarchy-shell", "shell", "switchBackground", str(self.cache/a), ""))
        self.assertTrue(managed.restore())

    def test_abandoned_request_after_logout_recovers_only_when_old_instance_gone(self):
        managed = self.managed()
        original = managed.open()
        with patch("hyprland_wallpaper.command", side_effect=Refusal("ambiguous")):
            with self.assertRaisesRegex(Refusal, "ambiguous"):
                managed.publish(original, None, png(1))
        name = frame_name(png(1))
        self.assertEqual(self.now, self.original)
        self.backend.signature = "new-session"
        self.previous_gone.return_value = False
        with self.assertRaisesRegex(Refusal, "still running"):
            managed.restore(explicit=True)
        self.assertIsNotNone(managed.receipt())
        self.assertTrue((self.cache / name).exists())
        self.previous_gone.return_value = True
        self.assertTrue(managed.restore(explicit=True))
        self.assertEqual(self.calls, [])
        self.assertEqual(self.now, self.original)
        self.assertIsNone(managed.receipt())
        self.assertEqual(managed.frames(), [])
        self.assertEqual(managed.open().image, self.original.as_uri())

    def test_unified_restore_waits_for_pending_omarchy_switch(self):
        import desktop_wayland as cli
        managed = self.managed()
        original = managed.open()
        with patch("hyprland_wallpaper.command", side_effect=Refusal("ambiguous")):
            with self.assertRaisesRegex(Refusal, "ambiguous"):
                managed.publish(original, None, png(1))
        name = frame_name(png(1))
        self.late = (2, self.cache / name)
        calls = 0
        def busy():
            nonlocal calls
            calls += 1
            if calls <= 2:
                raise Refusal("Omarchy shell switch busy")
            return self.read()
        # This is the actual route and real settled()/restore() logic. A
        # preliminary read from select() would refuse before reaching it.
        with patch.object(self.backend, "read", side_effect=busy), \
                patch("desktop_wayland.wayland_socket", return_value="wayland-1"), \
                patch("desktop_wayland.desktop_name", return_value="hyprland"), \
                patch("desktop_wayland.hyprland.Hyprland", return_value=self.backend), \
                patch("desktop_wayland.session_lock", side_effect=lambda *_: nullcontext()), \
                patch("desktop_wayland.cache_locked", return_value=nullcontext(self.fd)):
            self.assertEqual(cli.main(["restore", "--cache", str(self.cache)]), 0)
        self.assertEqual(self.now, self.original)
        self.assertIsNone(managed.receipt())
        self.assertEqual(managed.frames(), [])

    def test_short_shell_restart_recovers_before_refresh(self):
        managed = self.managed()
        original = managed.open()
        a = managed.publish(original, None, png(1))
        calls = 0
        def restarting():
            nonlocal calls
            calls += 1
            if calls <= 2:
                raise Refusal("shell restarting")
            return self.read()
        with patch.object(self.backend, "read", side_effect=restarting):
            b = managed.publish(original, a, png(2))
        self.assertEqual(self.now, self.cache / b)
        self.assertTrue(managed.restore())

    def test_unconfirmed_queued_switch_keeps_receipt_then_recovers(self):
        managed = self.managed()
        original = managed.open()
        with patch("hyprland_wallpaper.command", side_effect=Refusal("ambiguous")):
            with self.assertRaisesRegex(Refusal, "ambiguous"):
                managed.publish(original, None, png(1))
        name = frame_name(png(1))
        with patch.object(self.backend, "settled", side_effect=Refusal("unconfirmed")):
            with self.assertRaisesRegex(Refusal, "unconfirmed"):
                managed.restore()
        self.assertIsNotNone(managed.receipt())
        self.assertTrue((self.cache / name).exists())
        # A later request really settles, then restoration is safe.
        self.late = (3, self.cache / name)
        self.assertTrue(managed.restore(explicit=True))
        self.assertEqual(self.now, self.original)
        self.assertEqual(managed.frames(), [])


class BackendChoiceTests(unittest.TestCase):
    def test_omarchy_detection_never_falls_through(self):
        with patch.dict(os.environ, {"OMARCHY_PATH": "/opt/omarchy"}, clear=True), patch("hyprland_wallpaper.shutil.which", return_value=None):
            self.assertEqual(choose_backend("auto"), "omarchy")
            with self.assertRaises(Refusal):
                choose_backend("hyprpaper")
            with patch("hyprland_wallpaper.session", return_value=("hyprctl", "instance")), patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1"}):
                with self.assertRaisesRegex(Refusal, "native shell"):
                    Hyprland("auto")
        with patch.dict(os.environ, {}, clear=True), patch("hyprland_wallpaper.shutil.which", return_value=None):
            self.assertEqual(choose_backend("auto"), "hyprpaper")

    def test_session_refuses_root_nonwayland_and_missing_signature(self):
        env = {"HYPRLAND_INSTANCE_SIGNATURE": "instance", "XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-1"}
        with patch("hyprland_wallpaper.sys.platform", "linux"), \
                patch("hyprland_wallpaper.shutil.which", return_value="/mock/hyprctl"), \
                patch("hyprland_wallpaper.check_instance") as check:
            with patch.dict(os.environ, env, clear=True), patch("hyprland_wallpaper.os.geteuid", return_value=1000):
                self.assertEqual(session(), ("/mock/hyprctl", "instance"))
            check.assert_called_once_with("/mock/hyprctl", "instance", "wayland-1")
            check.reset_mock()
            for uid, values in ((0, env), (1000, {**env, "XDG_SESSION_TYPE": "x11"}),
                                (1000, {**env, "HYPRLAND_INSTANCE_SIGNATURE": ""}),
                                (1000, {**env, "WAYLAND_DISPLAY": ""})):
                with self.subTest(uid=uid, values=values), patch.dict(os.environ, values, clear=True), \
                        patch("hyprland_wallpaper.os.geteuid", return_value=uid), \
                        self.assertRaisesRegex(Refusal, "local non-root Hyprland"):
                    session()
            check.assert_not_called()

    def test_backend_cache_marker_refuses_wrong_owner(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory).resolve() / "cache"
            with cache_locked(cache, owner=b"xplanet-hyprland-omarchy-managed-v2\n"):
                pass
            with self.assertRaisesRegex(Refusal, "cache format"):
                with cache_locked(cache, owner=b"xplanet-hyprland-hyprpaper-managed-v2\n"):
                    self.fail("wrong backend opened the cache")

    def test_native_command_accepts_empty_success_but_not_error(self):
        from hyprland_wallpaper import command
        self.assertEqual(command("/bin/sh", "-c", "exit 0"), "")
        with self.assertRaises(Refusal):
            command("/bin/sh", "-c", "exit 1")

    def test_command_timeout_is_refused(self):
        import subprocess
        from hyprland_wallpaper import command
        with patch("wayland_session.subprocess.run", side_effect=subprocess.TimeoutExpired("hyprctl", 5)):
            with self.assertRaisesRegex(Refusal, "usable reply"):
                command("hyprctl", "hyprpaper", "listactive")

    def test_previous_compositor_absence_is_verified(self):
        backend = Hyprland.__new__(Hyprland)
        backend.ctl, backend.signature, backend.wayland = "hyprctl", "new", "wayland-1"
        new = {"instance": "new", "wl_socket": "wayland-1"}
        old = {"instance": "old", "wl_socket": "wayland-2"}
        with patch("hyprland_wallpaper.check_instance"):
            for rows, expected in (([new, old], False), ([new], True)):
                with patch("hyprland_wallpaper.command", return_value=json.dumps(rows)):
                    self.assertEqual(backend.previous_instance_gone("old"), expected)
            with patch("hyprland_wallpaper.command", return_value=json.dumps([old])), self.assertRaises(Refusal):
                backend.previous_instance_gone("old")


if __name__ == "__main__":
    unittest.main()
