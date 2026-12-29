import os
import json
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from layer_wallpaper import LayerSession, Output, OWNER, spawn_swaybg
from wayland_session import cache_locked, Refusal, RenderFailure
from test_gnome_wallpaper import frame


class Child:
    def __init__(self, failed=False):
        self.status = 1 if failed else None

    def poll(self):
        return self.status

    def wait(self, timeout=None):
        if self.status is None:
            raise subprocess.TimeoutExpired("swaybg", timeout)
        return self.status

    def terminate(self):
        self.status = -signal.SIGTERM


class Backend:
    desktop = "sway"
    output = Output("DP-1", 1920, 1080, 1, "normal")
    fail = False

    def require_swaybg(self):
        pass

    def display(self):
        return self.output

    def launch(self, output, path):
        return Child(self.fail)


class LayerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.cache = self.root / "cache"
        self.backend = Backend()
        fd = self.enterContext(cache_locked(self.cache, owner=OWNER))
        self.session = LayerSession(self.backend, self.cache, fd)

    def test_replace_and_restore(self):
        output = self.session.open()
        first = self.session.publish(output, None, frame(1))
        child = self.session.child
        self.assertEqual(self.session.publish(output, first, frame(1)), first)
        self.assertIs(self.session.child, child)
        second = self.session.publish(output, first, frame(2))
        self.assertNotEqual(second, first)
        self.assertIsNotNone(child.poll())
        live = self.session.child
        self.session.restore()
        self.assertIsNotNone(live.poll())
        self.assertFalse((self.cache / first).exists())
        self.assertFalse((self.cache / second).exists())

    def test_failed_candidate_keeps_old_child(self):
        output = self.session.open()
        first = self.session.publish(output, None, frame(1))
        child = self.session.child
        self.backend.fail = True
        with self.assertRaises(RenderFailure):
            self.session.publish(output, first, frame(2))
        self.assertIs(self.session.child, child)
        self.assertIsNone(child.poll())
        self.assertEqual((self.cache / first).read_bytes(), frame(1))
        self.session.restore()

    def test_display_change_never_launches(self):
        output = self.session.open()
        self.backend.output = Output("DP-2", 1920, 1080, 1, "normal")
        with self.assertRaisesRegex(Refusal, "display changed"):
            self.session.publish(output, None, frame(1))
        self.assertIsNone(self.session.child)

    def test_output_shapes(self):
        sway = {"active": True, "name": "DP-1", "current_mode": {"width": 1920, "height": 1080},
                "scale": 1.0, "transform": "normal"}
        niri = {"name": "DP-1", "current_mode": 0, "modes": [sway["current_mode"]],
                "logical": {"scale": 1.0, "transform": "Normal"}}
        self.assertEqual(Output.parse("sway", json.dumps([sway])).name, "DP-1")
        self.assertEqual(Output.parse("niri", json.dumps({"DP-1": niri})).name, "DP-1")
        for desktop, rows in (("sway", [sway, sway]), ("niri", {"DP-1": niri, "DP-2": niri})):
            with self.assertRaises(Refusal):
                Output.parse(desktop, json.dumps(rows))


if __name__ == "__main__":
    unittest.main()
