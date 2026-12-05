from __future__ import annotations

import os
import struct
import subprocess
import sys
import tempfile
import unittest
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
    def __init__(self):
        self.current = ("file:///old-light", "file:///old-dark")
        self.calls = 0
        self.success = True

    def read(self):
        return self.current

    def set_both(self, uri):
        self.calls += 1
        if self.success:
            self.current = (uri, uri)


class Check(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="xp-gnome-headless.")
        self.addCleanup(self.tmp.cleanup)
        self.location = Path(self.tmp.name)
        self.source = self.location / "new.png"
        self.cache = self.location / "private cache"
        self.mock = Mock()

    def publish(self, value):
        self.source.write_bytes(frame(value))
        return xp.publish(self.source, self.cache, self.mock)

    def names(self):
        return sorted(p.name for p in self.cache.glob("frame-*.png"))

    def test_repeat_updating_retains_only_current_and_previous(self):
        for i in range(1, 21):
            previous = self.mock.read()[0]
            digest = self.publish(i)
            self.assertTrue((self.cache / f"frame-{digest}.png").is_file())
            self.assertEqual(len(self.names()), min(i, 2))
            if i > 1:
                self.assertIsNotNone(xp.keep_name(previous, self.cache))
                self.assertIn(xp.keep_name(previous, self.cache), self.names())
        self.assertEqual(self.mock.calls, 20)
        self.assertEqual(self.publish(20), digest)
        self.assertEqual(self.mock.calls, 20)
        self.assertEqual(len(self.names()), 1)

    def test_malformed_frames_never_change_settings_or_files(self):
        self.publish(1)
        before = self.mock.read()
        files = self.names()
        for defect in (
            b"not a PNG", frame(3)[:-1], frame(3) + b"extra", frame(4, dimensions=(99999, 1)),
            frame(3, compressed=b"invalid compressed stream"),
            frame(3, compressed=zlib.compress(bytes(1000))),
            frame(3, compressed=zlib.compress(bytes([5]) + bytes(19))),
            frame(3, compressed=zlib.compress(bytes(20)) + zlib.compress(bytes(20))),
        ):
            self.source.write_bytes(defect)
            with self.assertRaises(xp.Refusal):
                xp.publish(self.source, self.cache, self.mock)
        self.assertEqual(self.mock.read(), before)
        self.assertEqual(self.names(), files)
        self.assertEqual(self.mock.calls, 1)

    def test_failed_backend_retains_old_and_recovers_without_accumulating(self):
        self.publish(1)
        before = self.mock.read()
        for i in range(2, 12):
            self.mock.success = False
            with self.assertRaisesRegex(xp.Refusal, "did not confirm"):
                self.publish(i)
            self.assertEqual(self.mock.read(), before)
            self.assertEqual(len(self.names()), 2)
            self.assertIn(xp.keep_name(before[0], self.cache), self.names())
        self.mock.success = True
        self.publish(13)
        self.assertEqual(len(self.names()), 2)

    def test_handles_partial_report_and_distinct_light_dark_inputs(self):
        self.publish(1)
        first = self.mock.read()[0]
        self.publish(2)
        second = self.mock.read()[0]
        self.mock.current = (first, second)
        self.publish(3)
        self.assertEqual(len(self.names()), 3)
        self.assertIn(xp.keep_name(first, self.cache), self.names())
        self.assertIn(xp.keep_name(second, self.cache), self.names())
        self.publish(4)
        self.assertEqual(len(self.names()), 2)

    def test_no_inheritance_of_preexisting_cache_dir(self):
        self.cache.mkdir(mode=0o700)
        unrelated = self.cache / ("frame-" + "a" * 64 + ".png")
        unrelated.write_text("keep this")
        with self.assertRaisesRegex(xp.Refusal, "not an Xplanet cache"):
            self.publish(1)
        self.assertEqual(unrelated.read_text(), "keep this")
        self.assertEqual(self.mock.calls, 0)

    def test_refuses_other_publisher_and_symlinked_input(self):
        with xp.cache_locked(self.cache):
            with self.assertRaisesRegex(xp.Refusal, "holds the cache lock"):
                self.publish(1)
        target = self.location / "target"
        self.source.rename(target)
        self.source.symlink_to(target)
        with self.assertRaises(OSError):
            xp.publish(self.source, self.cache, self.mock)
        self.assertEqual(self.mock.calls, 0)

    def test_interrupted_temp_is_reclaimed_on_next_valid_frame(self):
        self.publish(1)
        tmp = self.cache / ".pending"
        tmp.write_bytes(b"interrupted")
        tmp.chmod(0o600)
        self.publish(2)
        self.assertFalse(tmp.exists())
        self.assertEqual(len(self.names()), 2)

    def test_undecodable_existing_digest_not_replaced(self):
        self.publish(10)
        existing = next(self.cache.glob("frame-*.png"))
        existing.write_bytes(b"unexpected")
        with self.assertRaisesRegex(xp.Refusal, "immutable name"):
            self.publish(10)
        self.assertEqual(existing.read_bytes(), b"unexpected")
        self.assertEqual(self.mock.calls, 1)

    def test_actual_gio_settings_with_isolated_keyfile_backend(self):
        self.assertEqual(os.environ.get("GSETTINGS_BACKEND"), "keyfile")
        self.assertTrue(os.environ.get("XP_TEST_ONLY"))
        settings = xp.GnomeSettings()
        self.source.write_bytes(frame(10))
        digest = xp.publish(self.source, self.cache, settings)
        expected = (self.cache / f"frame-{digest}.png").as_uri()
        for key in xp.KEYS:
            read = subprocess.check_output(["gsettings", "get", xp.SCHEMA, key], text=True)
            self.assertEqual(read.strip(), f"'{expected}'")
        self.assertEqual(settings.read(), (expected, expected))

    def test_public_cli_never_allows_test_backend_application(self):
        self.source.write_bytes(frame(10))
        cmd = [sys.executable, str(HERE.parent / "gnome_wallpaper.py")]
        result = subprocess.run(
            [*cmd, "--apply", str(self.source), "--cache", str(self.cache)],
            capture_output=True, text=True,
            env={**os.environ, "XDG_CURRENT_DESKTOP": "GNOME", "XDG_SESSION_TYPE": "wayland",
                 "DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent/xplanet-not-connected"},
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("logged-in GNOME Wayland session", result.stderr)
        self.assertFalse(self.cache.exists())
        checked = subprocess.check_output([*cmd, "--check-frame", str(self.source)], text=True)
        self.assertRegex(checked.strip(), r"^[0-9a-f]{64}$")


if __name__ == "__main__":
    unittest.main(verbosity=2)
