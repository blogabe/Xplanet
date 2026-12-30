from argparse import Namespace
from pathlib import Path
import tempfile
import json
import unittest
from unittest.mock import patch

from wayland_session import cache_locked
from plasma_wallpaper import OWNER, PlasmaSession as Session
from wayland_session import RECEIPT, RenderFailure, run
from plasma_wallpaper import PICTURE, Picture, Plasma, Refusal


ORIGINAL = Picture("01234567-89ab-4cde-8fab-0123456789ab", 1, PICTURE, "")


class Backend:
    check_original = staticmethod(Plasma.check_original)

    def __init__(self):
        self.now = ORIGINAL
        self.fail_after_apply = False

    def read(self):
        return self.now

    def live_image(self):
        return self.now.image

    def replace(self, expected, candidate):
        assert self.now == expected
        self.now = Picture(expected.activity, expected.desktop, PICTURE, candidate.as_uri())
        if self.fail_after_apply:
            raise Refusal("uncertain write")
        return self.now

    def restore(self, expected, original):
        assert self.now == expected
        self.now = original
        return self.now


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.cache = self.root / "cache"
        self.backend = Backend()
        fd = self.enterContext(cache_locked(self.cache, owner=OWNER))
        self.session = Session(self.backend, self.cache, fd)

    def test_malformed_receipt_and_prior_session_preserved(self):
        original = self.session.open()
        name = self.session.publish(original, None, b"frame")
        receipt = self.cache / RECEIPT
        valid = json.loads(receipt.read_text())
        with self.assertRaisesRegex(Refusal, "prior session"):
            self.session.open()
        for corrupt in ({**valid, "current": "../unrelated.png"},
                        {**valid, "pending": name},
                        {**valid, "original": {**valid["original"], "plugin": "slideshow"}}):
            with self.subTest(corrupt=corrupt):
                raw = json.dumps(corrupt).encode()
                receipt.write_bytes(raw)
                before = self.backend.now
                with self.assertRaisesRegex(Refusal, "invalid Plasma restore receipt"):
                    self.session.restore()
                self.assertEqual(self.backend.now, before)
                self.assertEqual(receipt.read_bytes(), raw)
                self.assertEqual((self.cache / name).read_bytes(), b"frame")
        receipt.write_text(json.dumps(valid))
        self.assertTrue(self.session.restore())

    def test_two_slots_and_clean_restore(self):
        original = self.session.open()
        one = self.session.publish(original, None, b"frame one")
        self.assertEqual(self.session.publish(original, one, b"frame one"), one)
        two = self.session.publish(original, one, b"frame two")
        self.assertNotEqual(one, two)
        self.assertEqual(self.session.publish(original, two, b"frame three"), one)
        self.assertEqual((self.cache / two).read_bytes(), b"frame two")
        self.assertTrue(self.session.restore())
        self.assertEqual(self.backend.now, original)
        self.assertFalse((self.cache / RECEIPT).exists())

    def test_uncertain_apply_has_recoverable_receipt(self):
        original = self.session.open()
        self.backend.fail_after_apply = True
        with self.assertRaisesRegex(Refusal, "uncertain write"):
            self.session.publish(original, None, b"frame")
        self.assertNotEqual(self.backend.now, original)
        self.assertTrue(self.session.restore())
        self.assertEqual(self.backend.now, original)

    def test_restore_never_overwrites_manual_change(self):
        original = self.session.open()
        one = self.session.publish(original, None, b"frame")
        self.backend.now = Picture(original.activity, original.desktop, PICTURE, "file:///manual.png")
        with self.assertRaisesRegex(Refusal, "selection changed"):
            self.session.publish(original, one, b"would overwrite")
        with self.assertRaisesRegex(Refusal, "outside Xplanet"):
            self.session.restore()
        self.assertEqual(self.backend.now.image, "file:///manual.png")
        self.assertTrue((self.cache / RECEIPT).exists())

    def test_initial_failure_does_not_write(self):
        with patch("wayland_session.render", side_effect=RenderFailure), patch("wayland_session.log_identity") as log:
            with self.assertRaisesRegex(Refusal, "initial render failed"):
                run(Namespace(interval=1), self.session, lambda: False)
        log.assert_called_once()
        self.assertEqual(self.backend.now, ORIGINAL)
        self.assertFalse((self.cache / RECEIPT).exists())

    def test_later_render_failure_retains_current_until_stop(self):
        stopped = False
        def failure():
            nonlocal stopped
            self.assertEqual(self.backend.now.image, (self.cache / "frame-a.png").as_uri())
            stopped = True
            raise RenderFailure
        with patch("wayland_session.render", side_effect=[b"frame"]) as renderer, patch("wayland_session.log_identity") as log:
            def next_turn(_delay):
                renderer.side_effect = lambda *_: failure()
            with patch("wayland_session.time.sleep", side_effect=next_turn), patch(
                "wayland_session.time.monotonic", side_effect=[0, 0, 1, 2]
            ):
                run(Namespace(interval=1), self.session, lambda: stopped)
        log.assert_called_once()
        self.assertTrue(stopped)
        self.assertEqual(self.backend.now, ORIGINAL)

    def test_cache_binding_refuses_a_different_activity(self):
        self.session.open()
        self.backend.now = Picture("87654321-89ab-4cde-8fab-0123456789ab", 1, PICTURE, "")
        with self.assertRaisesRegex(Refusal, "another Plasma"):
            self.session.open()


if __name__ == "__main__":
    unittest.main()
