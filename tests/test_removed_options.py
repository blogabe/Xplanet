"""Removed options and settings are refused, and nothing on disk changes."""
import os
import shutil
import subprocess
import sys

from .support import PROJECT, Sandbox

HANDOFF_OPTIONS = ("--export-handoff", "--check-handoff", "--apply-handoff",
                   "--select-revision", "--use-legacy", "--show-selection")


def snapshot(base):
    """Record every path with its mode, modification time and content."""
    result = {}
    for path in sorted(base.rglob("*")):
        info = path.lstat()
        content = (os.readlink(path) if path.is_symlink()
                   else path.read_bytes() if path.is_file() else None)
        result[str(path.relative_to(base))] = (info.st_mode, info.st_mtime_ns, content)
    return result


class RemovedOptionTests(Sandbox):
    def setUp(self):
        super().setUp()
        self.checkout = self.base / "checkout"
        shutil.copytree(PROJECT / "scripts", self.checkout / "scripts", symlinks=True,
                        ignore=shutil.ignore_patterns("__pycache__"))
        self.calls = self.base.parent / (self.base.name + "-calls")
        self.addCleanup(self.calls.unlink, missing_ok=True)
        self.tools = self.base / "tools"
        self.tools.mkdir()
        for name in ("brew", "git", "curl", "launchctl", "pkill", "xplanet", "xplanet2"):
            tool = self.tools / name
            tool.write_text(f'#!/bin/sh\necho "{name} $*" >> "{self.calls}"\nexit 97\n')
            tool.chmod(0o700)
        # A personal 1.6.2 setup with an applied legacy scene, and old installations.
        for name, text in {
            "checkout/config/xp.conf": "[earth]\nmap=day.png\n",
            "checkout/config/xp.def": f'echo sourced >> "{self.calls}"\n',
            "checkout/config/totalmarker.ini": "CloudProvider=Xeric\n",
            "checkout/config/desktop.scene": '{"schema":1,"revision":"old"}\n',
            "checkout/config/handoffs/old/scene.conf": "[earth]\n",
            "checkout/markers/earth": "0 0 \"Here\"\n",
            "checkout/.state/xplanet/renderer.path": f"{self.base}/Cellar/xplanet/1.6.2/bin/xplanet\n",
            "Cellar/xplanet/1.6.2/bin/xplanet": "old renderer\n",
            "Cellar/xplanet/1.6.2/INSTALL_RECEIPT.json": '{"used_options":["--with-pango"]}\n',
            "Cellar/xplanet2-cspice/2.2.0/bin/xplanet2": "retired renderer\n",
            "home/Library/LaunchAgents/local.xplanet.desktop.plist": "<plist/>\n",
        }.items():
            path = self.base / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.environment = {
            "HOME": str(self.base / "home"), "PATH": f"{self.tools}:/usr/bin:/bin",
            "TOTALMARKER_PYTHON": sys.executable, "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": str(self.checkout / "scripts"), "TERM": "dumb"}

    def assert_refused(self, command, *messages):
        with self.subTest(command=[str(part) for part in command]):
            before = snapshot(self.base)
            result = subprocess.run([str(part) for part in command], cwd=self.checkout,
                                    env=self.environment, input="y\ny\ny\n", text=True,
                                    capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            for message in messages:
                self.assertIn(message, result.stdout + result.stderr)
            self.assertNotIn("private.invalid", result.stdout + result.stderr)
            self.assertEqual(snapshot(self.base), before)
            self.assertFalse(self.calls.exists(), self.calls.exists() and self.calls.read_text())

    def test_legacy_scene_options(self):
        launcher = self.checkout / "scripts/xplanet.sh"
        for flag in HANDOFF_OPTIONS:
            for value in ((), ("config/handoffs/old",)):
                self.assert_refused([launcher, "config", flag, *value])
                # The same options in a terminal, once the editor's environment is ready.
                self.assert_refused(
                    [sys.executable, "-P", "-s", "-B", "-m", "configurator", "--root",
                     self.checkout, flag, *value], "unrecognized arguments: " + flag)
        self.assert_refused([launcher, "setup", "--check-handoff", "config/handoffs/old"])
