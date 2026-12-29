from argparse import Namespace
import os
import json
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from layer_wallpaper import LayerSession, Output, OWNER, spawn_swaybg, stop_child, load_failure
from wayland_session import cache_locked, Refusal, RenderFailure, run
from test_gnome_wallpaper import frame


class Child:
    def __init__(self, failed=False, message=b""):
        self.status = 1 if failed else None
        self.xplanet_stderr = tempfile.TemporaryFile(mode="w+b")
        self.xplanet_stderr.write(message)
        self.xplanet_stderr.flush()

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
    message = b""

    def require_swaybg(self):
        pass

    def display(self):
        return self.output

    def launch(self, output, path):
        return Child(self.fail, self.message)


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

    def test_live_child_reporting_failed_to_load_never_replaces_old(self):
        output = self.session.open()
        first = self.session.publish(output, None, frame(1))
        old = self.session.child
        broken = Child(message=b"00:00:00.001 [ERROR] Failed to load image /unreadable.png\n")
        with patch.object(self.backend, "launch", return_value=broken):
            with self.assertRaisesRegex(RenderFailure, "Failed to load"):
                self.session.publish(output, first, frame(2))
        self.assertIs(self.session.child, old)
        self.assertIsNone(old.poll())
        self.assertIsNotNone(broken.poll())
        self.assertTrue(broken.xplanet_stderr.closed)
        self.assertEqual((self.cache / first).read_bytes(), frame(1))
        self.session.restore()

    def test_initial_live_load_failure_never_commits(self):
        output = self.session.open()
        self.backend.message = b"Failed to load image"
        with self.assertRaisesRegex(RenderFailure, "Failed to load"):
            self.session.publish(output, None, frame(1))
        self.assertIsNone(self.session.child)
        self.session.restore()

    def test_initial_failure_reports_image_load_diagnostic(self):
        self.backend.message = b"Failed to load image"
        with patch("wayland_session.render", return_value=frame(1)), \
                patch("wayland_session.log_identity"):
            with self.assertRaisesRegex(Refusal, "initial render failed.*Failed to load"):
                run(Namespace(interval=1), self.session, lambda: False)
        self.assertIsNone(self.session.child)
        self.assertFalse(any(self.cache.glob("frame-*.png")))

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


class LifetimeTests(unittest.TestCase):
    def test_registration_race_refuses_child_if_parent_changed(self):
        def fake_popen(*args, **kwargs):
            kwargs["preexec_fn"]()
        with patch("layer_wallpaper.ctypes.CDLL") as libc, \
                patch("layer_wallpaper.os.getpid", return_value=42), \
                patch("layer_wallpaper.os.getppid", return_value=1), \
                patch("layer_wallpaper.os._exit", side_effect=SystemExit(127)), \
                patch("layer_wallpaper.subprocess.Popen", side_effect=fake_popen):
            libc.return_value.prctl.return_value = 0
            with self.assertRaises(SystemExit):
                spawn_swaybg(["mock"])
            libc.return_value.prctl.assert_called_once_with(1, signal.SIGKILL, 0, 0, 0)

    @unittest.skipUnless(sys.platform == "linux", "Linux swaybg child lifecycle")
    def test_real_live_child_reports_stderr_without_exiting(self):
        code = "import sys,time; print('Failed to load image',file=sys.stderr,flush=True);time.sleep(60)"
        child = spawn_swaybg([sys.executable, "-c", code])
        try:
            with self.assertRaises(subprocess.TimeoutExpired):
                child.wait(timeout=1)
            self.assertIsNone(child.poll())
            self.assertIn("Failed to load", load_failure(child))
        finally:
            stop_child(child)
        self.assertTrue(child.xplanet_stderr.closed)

    @unittest.skipUnless(sys.platform == "linux", "Linux swaybg child lifecycle")
    def test_real_child_can_allocate_multimegabyte_picture_buffer(self):
        # swaybg grows its shared-memory drawing file before attaching it.
        # A process-wide file-size cap would kill the child during this
        # ordinary allocation, even though its stderr is tiny.
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "picture-buffer"
            size = 4 * 1024 * 1024
            code = ("import sys,time; "
                    "f=open(sys.argv[1],'wb'); f.write(b'x'*int(sys.argv[2])); "
                    "f.flush(); f.close(); time.sleep(60)")
            child = spawn_swaybg([sys.executable, "-c", code, str(target), str(size)])
            try:
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and child.poll() is None:
                    if target.exists() and target.stat().st_size == size:
                        break
                    time.sleep(.02)
                self.assertIsNone(child.poll(), "picture buffer allocation killed the child")
                self.assertEqual(target.stat().st_size, size)
                self.assertIsNone(load_failure(child))
            finally:
                stop_child(child)

    @unittest.skipUnless(sys.platform == "linux", "Linux parent-death signal")
    def test_both_real_children_die_with_parent_during_handoff(self):
        script = ("from layer_wallpaper import spawn_swaybg; import sys,time;"
                  "a=spawn_swaybg([sys.executable,'-c','import time;time.sleep(60)']);"
                  "b=spawn_swaybg([sys.executable,'-c','import time;time.sleep(60)']);"
                  "print(a.pid,b.pid,flush=True);time.sleep(60)")
        with subprocess.Popen([sys.executable, "-B", "-c", script],
                              stdout=subprocess.PIPE, text=True) as parent:
            try:
                line = parent.stdout.readline()
                children = [int(x) for x in line.split()]
                self.assertEqual(len(children), 2)
                parent.kill()
                parent.wait(timeout=3)
                deadline = time.monotonic() + 5
                def gone(pid):
                    try:
                        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z"
                    except FileNotFoundError:
                        return True
                while time.monotonic() < deadline and not all(gone(pid) for pid in children):
                    time.sleep(.05)
                self.assertTrue(all(gone(pid) for pid in children))
            finally:
                if parent.poll() is None:
                    parent.kill()
                    parent.wait(timeout=3)


if __name__ == "__main__":
    unittest.main()
