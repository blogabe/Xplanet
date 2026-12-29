from __future__ import annotations

import os
import json
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock as MagicMock
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import gnome_wallpaper as xp


def chunk(name, data):
    body = name + data
    return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))


def frame(value, *, dimensions=(3, 2), compressed=None):
    header = struct.pack(">IIBBBBB", *dimensions, 8, 2, 0, 0, 0)
    raw = (b"\0" + bytes([value, 11, 13]) * 3) * 2
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(
        b"IDAT", zlib.compress(raw) if compressed is None else compressed
    ) + chunk(b"IEND", b"")


class Mock:
    display = ["DP-1", 1920, 1080]
    def __init__(self):
        self.values = ["file:///default-light", "file:///old-dark"]
        self.users = [None, "file:///old-dark"]
        self.writable = [True, True]
        self.options = "zoom"
        self.fail = False

    def read_settings(self):
        return dict(values=list(self.values), users=list(self.users),
                    writable=list(self.writable), options=self.options)

    def read(self):
        if self.display is None:
            raise xp.Refusal("requires exactly one active, non-mirrored GNOME display")
        return dict(display=list(self.display), settings=self.read_settings())

    def apply(self, expected, uri):
        assert self.read() == expected
        self.values[0] = self.users[0] = uri
        if self.fail:
            raise xp.Refusal("interrupted apply")
        self.values[1] = self.users[1] = uri
        return self.read()

    def restore_key(self, index, uri, original):
        assert self.values[index] == uri
        self.users[index] = original
        self.values[index] = original if original is not None else "file:///default-light"


class Check(unittest.TestCase):
    def setUp(self):
        from wayland_session import cache_locked
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.cache = self.root / "cache"
        self.mock = Mock()
        fd = self.enterContext(cache_locked(self.cache, owner=xp.OWNER))
        self.session = xp.GnomeSession(self.mock, self.cache, fd)

    def test_receipt_refuses_unknown_and_self_referential_values(self):
        original = self.session.open()
        self.session.publish(original, None, frame(1))
        receipt = self.cache / xp.RECEIPT
        valid = json.loads(receipt.read_text())
        with self.assertRaisesRegex(xp.Refusal, "prior GNOME session"):
            self.session.open()
        for corrupt in ({**valid, "version": 99},
                        {**valid, "uri": "file:///unrelated"},
                        {**valid, "original": [self.session.uri, None]},
                        {**valid, "original": ["file:///old"]}):
            with self.subTest(corrupt=corrupt):
                raw = json.dumps(corrupt).encode()
                receipt.write_bytes(raw)
                before = self.mock.read()
                with self.assertRaisesRegex(xp.Refusal, "invalid GNOME restore receipt"):
                    self.session.restore()
                self.assertEqual(self.mock.read(), before)
                self.assertEqual(receipt.read_bytes(), raw)
                self.assertEqual((self.cache / xp.FRAME).read_bytes(), frame(1))
        receipt.write_text(json.dumps(valid))
        self.assertTrue(self.session.restore())

    def test_other_cache_managed_frame_cannot_be_adopted(self):
        from wayland_session import cache_locked
        other = self.root / "other"
        with cache_locked(other, owner=xp.OWNER) as fd:
            prior = xp.GnomeSession(self.mock, other, fd)
            prior.publish(prior.open(), None, frame(1))
        with self.assertRaisesRegex(xp.Refusal, "restore the existing Xplanet GNOME cache"):
            self.session.open()
        self.assertEqual(self.mock.values, [(other / xp.FRAME).as_uri()] * 2)
        self.assertFalse((self.cache / xp.RECEIPT).exists())

    def test_changed_display_or_policy_retains_previous_picture(self):
        original = self.session.open()
        current = self.session.publish(original, None, frame(1))
        for field, new in (("display", ["DP-2", 1920, 1080]), ("options", "none"),
                           ("writable", [True, False])):
            before = getattr(self.mock, field)
            setattr(self.mock, field, new)
            with self.subTest(field=field), self.assertRaisesRegex(xp.Refusal, "display or wallpaper policy changed"):
                self.session.publish(original, current, frame(2))
            self.assertEqual((self.cache / xp.FRAME).read_bytes(), frame(1))
            setattr(self.mock, field, before)
        self.assertTrue(self.session.restore())

    def test_settings_helper_requires_real_gnome_session(self):
        env = {"XDG_CURRENT_DESKTOP": "ubuntu:GNOME",
               "DBUS_SESSION_BUS_ADDRESS": "unix:path=/mock",
               "GSETTINGS_BACKEND": "dconf"}
        # Simulate only the verified Wayland socket boundary. All other
        # environment checks are real; no settings interface may open on refusal.
        with patch("gnome_wallpaper.wayland_socket", return_value="wayland-1"), \
                patch("gnome_wallpaper.GnomeSettings") as settings:
            with patch.dict(os.environ, env, clear=True):
                self.assertEqual(xp.require_session(), "wayland-1")
            for bad in ({"XDG_CURRENT_DESKTOP": "KDE"},
                        {"DBUS_SESSION_BUS_ADDRESS": ""},
                        {"GSETTINGS_BACKEND": "keyfile"}):
                with self.subTest(bad=bad), patch.dict(os.environ, {**env, **bad}, clear=True), \
                        self.assertRaisesRegex(xp.Refusal, "logged-in GNOME Wayland session and real dconf"):
                    xp.rpc({"action": "read"})
            settings.assert_not_called()

    def test_same_file_replaced_and_restore_exact_user_values(self):
        self.mock.users[1] = self.mock.values[1] = "file:///default-dark"
        original = self.session.open()
        current = None
        for i in range(1, 21):
            current = self.session.publish(original, current, frame(i))
            self.assertEqual(current, xp.FRAME)
            self.assertEqual((self.cache / xp.FRAME).read_bytes(), frame(i))
            self.assertEqual(self.mock.values, [self.session.uri] * 2)
        self.session.restore()
        self.assertEqual(self.mock.users, [None, "file:///default-dark"])
        self.assertFalse((self.cache / xp.FRAME).exists())
        self.assertFalse((self.cache / xp.RECEIPT).exists())

    def test_malformed_frames_never_mutate(self):
        before = self.mock.read()
        for data in (b"not a PNG", frame(3)[:-1], frame(3) + b"extra",
                     frame(4, dimensions=(99999, 1)),
                     frame(3, compressed=b"invalid compressed stream"),
                     frame(3, compressed=zlib.compress(bytes(1000))),
                     frame(3, compressed=zlib.compress(bytes([5]) + bytes(19))),
                     frame(3, compressed=zlib.compress(bytes(20) + bytes(20)))):
            with self.assertRaises(xp.Refusal):
                self.session.publish(self.session.open(), None, data)
            self.assertEqual(self.mock.read(), before)
            self.assertFalse((self.cache / xp.FRAME).exists())

    def test_partial_apply_recoverable(self):
        self.mock.fail = True
        with self.assertRaisesRegex(xp.Refusal, "interrupted"):
            self.session.publish(self.session.open(), None, frame(1))
        self.assertTrue((self.cache / xp.RECEIPT).exists())
        self.session.restore()
        self.assertEqual(self.mock.users, [None, "file:///old-dark"])

    def test_changed_one_key_is_not_overwritten(self):
        original = self.session.open()
        current = self.session.publish(original, None, frame(1))
        self.mock.values[1] = self.mock.users[1] = "file:///manual"
        with self.assertRaisesRegex(xp.Refusal, "selection changed"):
            self.session.publish(original, current, frame(2))
        self.assertEqual((self.cache / xp.FRAME).read_bytes(), frame(1))
        self.session.restore()
        self.assertEqual(self.mock.users, [None, "file:///manual"])

    def test_display_state_refuses_multiple_or_mirrored_monitors(self):
        spec = ("DP-1", "vendor", "model", "serial")
        mode = ("1920x1080@60", 1920, 1080, 60., 1., [1.], {"is-current": True})
        physical = [(spec, [mode], {})]
        logical = (0, 0, 1., 0, True, [spec], {})
        self.assertEqual(xp.display_identity((1, physical, [logical], {}))[2:4], [1920, 1080])
        with self.assertRaises(xp.Refusal):
            xp.display_identity((1, physical, [logical, logical], {}))
        with self.assertRaises(xp.Refusal):
            xp.display_identity((1, physical, [(0, 0, 1., 0, True, [spec, spec], {})], {}))

    def test_restore_with_additional_display_and_service_owner_validation(self):
        original = self.session.open()
        current = self.session.publish(original, None, frame(1))
        self.mock.display = None
        with self.assertRaisesRegex(xp.Refusal, "exactly one"):
            self.session.publish(original, current, frame(2))
        self.assertTrue(self.session.restore())
        self.assertEqual(self.mock.users, [None, "file:///old-dark"])
        self.assertFalse((self.cache / xp.RECEIPT).exists())

        # Exercise the actual helper's service check. A recovery read must
        # succeed without asking for geometry; probe/run still require it.
        settings = xp.GnomeSettings.__new__(xp.GnomeSettings)
        settings.gio, settings.glib = MagicMock(), MagicMock()
        bus = settings.gio.bus_get_sync.return_value
        def call(_dest, _path, _iface, method, *_args):
            result = MagicMock()
            result.unpack.return_value = {"GetNameOwner": (":1.2",),
                "GetConnectionUnixProcessID": (123,),
                "GetCurrentState": (1, [], [(), ()], {})}[method]
            return result
        bus.call_sync.side_effect = call
        with patch("gnome_wallpaper.peer_pid", return_value=123), \
                patch("gnome_wallpaper.runtime_dir", return_value=self.root):
            self.assertEqual(settings.display("wayland-1", require_single=False), [])
            self.assertNotIn("GetCurrentState", [c.args[3] for c in bus.call_sync.call_args_list])
            with self.assertRaisesRegex(xp.Refusal, "exactly one"):
                settings.display("wayland-1")
            # The RPC actions themselves must opt out of geometry checks
            # during recovery, including both read and per-key restore.
            snapshot = self.mock.read_settings()
            with patch.object(settings, "state", return_value=snapshot), \
                    patch.object(settings, "restore_key") as restore, \
                    patch("gnome_wallpaper.GnomeSettings", return_value=settings):
                self.assertEqual(xp._rpc({"action": "read-settings"}, "wayland-1", settings)["settings"], snapshot)
                self.assertEqual(xp._rpc({"action": "restore", "index": 0, "uri": self.session.uri,
                                         "original": None}, "wayland-1", settings)["settings"], snapshot)
                restore.assert_called_once_with(0, self.session.uri, None)
                with self.assertRaisesRegex(xp.Refusal, "exactly one"):
                    xp._rpc({"action": "read"}, "wayland-1", settings)
        with patch("gnome_wallpaper.peer_pid", return_value=124), \
                patch("gnome_wallpaper.runtime_dir", return_value=self.root):
            with self.assertRaisesRegex(xp.Refusal, "does not own"):
                settings.display("wayland-1", require_single=False)

    def test_recheck_after_staging_before_picture_replacement(self):
        original = self.session.open()
        current = self.session.publish(original, None, frame(1))
        write = xp.new_file
        def change_during_stage(fd, name, data):
            write(fd, name, data)
            if name == xp.PENDING:
                self.mock.values[1] = self.mock.users[1] = "file:///manual-after-stage"
        with patch("gnome_wallpaper.new_file", side_effect=change_during_stage):
            with self.assertRaisesRegex(xp.Refusal, "selection changed"):
                self.session.publish(original, current, frame(2))
        self.assertEqual((self.cache / xp.FRAME).read_bytes(), frame(1))
        self.session.restore()
        self.assertEqual(self.mock.users, [None, "file:///manual-after-stage"])

    def test_locked_or_disabled_refused(self):
        self.mock.writable[1] = False
        with self.assertRaises(xp.Refusal):
            self.session.open()
        self.mock.writable[1] = True
        self.mock.options = "none"
        with self.assertRaises(xp.Refusal):
            self.session.open()

    def test_symlink_frame_is_not_replaced(self):
        target = self.root / "unrelated"
        target.write_bytes(b"keep")
        (self.cache / xp.FRAME).symlink_to(target)
        with self.assertRaises(OSError):
            self.session.publish(self.session.open(), None, frame(1))
        self.assertEqual(target.read_bytes(), b"keep")

    def test_interrupted_restore_keeps_receipt(self):
        original = self.session.open()
        self.session.publish(original, None, frame(1))
        restore = self.mock.restore_key
        def fail(index, uri, value):
            if index == 1:
                raise xp.Refusal("interrupted")
            return restore(index, uri, value)
        self.mock.restore_key = fail
        with self.assertRaises(xp.Refusal):
            self.session.restore()
        self.assertTrue((self.cache / xp.RECEIPT).exists())
        self.assertTrue((self.cache / xp.FRAME).exists())
        self.mock.restore_key = restore
        self.session.restore()
        self.assertEqual(self.mock.users, [None, "file:///old-dark"])

    @unittest.skipUnless(os.environ.get("XP_TEST_ONLY") == "1"
                         and os.environ.get("GSETTINGS_BACKEND") == "keyfile",
                         "requires isolated Gio schema via check.sh")
    def test_actual_gio_settings_with_isolated_keyfile_backend(self):
        settings = xp.GnomeSettings()
        for key in xp.KEYS:
            settings.obj.reset(key)
        settings.obj.set_string(xp.KEYS[1], "file:///mock-dark.png")
        settings.gio.Settings.sync()
        original = settings.state()
        self.assertEqual(original["users"], [None, "file:///mock-dark.png"])
        uri = "file:///test-managed.png"
        settings.set_both(original, uri)
        self.assertEqual(xp.GnomeSettings().state()["values"], [uri, uri])
        for i, value in enumerate(original["users"]):
            settings.restore_key(i, uri, value)
        self.assertEqual(xp.GnomeSettings().state()["users"], original["users"])

    def test_public_helper_refuses_non_live_environment(self):
        result = subprocess.run(
            [sys.executable, str(HERE.parent / "gnome_wallpaper.py"), "--settings-helper"],
            input='{"action":"read"}', capture_output=True, text=True,
            env={**os.environ, "GSETTINGS_BACKEND": "keyfile"},
        )
        self.assertNotEqual(result.returncode, 0)
        source = self.root / "test.png"
        source.write_bytes(frame(1))
        checked = subprocess.check_output(
            [sys.executable, str(HERE.parent / "gnome_wallpaper.py"), "--check-frame", str(source)], text=True)
        self.assertRegex(checked.strip(), r"^[0-9a-f]{64}$")


if __name__ == "__main__":
    unittest.main(verbosity=2)
