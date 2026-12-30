"""Removed options and settings are refused, and nothing on disk changes."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile

from .support import PROJECT, Sandbox

NO_CONFIGURATION = "no Xplanet 2 configuration in this checkout"
BUILD_FLAGS = ("--legacy-1.6", "--homebrew-v2-cspice", "--with-cspice", "--with-pango",
               "--with-netpbm", "--with-all", "--without-giflib", "--without-jpeg",
               "--without-jpeg-turbo", "--without-libpng", "--without-libtiff")
HANDOFF_OPTIONS = ("--export-handoff", "--check-handoff", "--apply-handoff",
                   "--select-revision", "--use-legacy", "--show-selection", "--legacy-1.6",
                   "--view")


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
        # The display lock lives outside the compared folder.
        runtime = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, runtime)
        getconf = self.tools / "getconf"
        getconf.write_text(f'#!/bin/sh\nprintf "%s\\n" "{runtime.resolve()}"\n')
        getconf.chmod(0o700)
        if sys.platform != "darwin":
            # The display lock calls the macOS stat by path, so this copy uses a stand-in.
            stat = self.tools / "stat"
            stat.write_text('#!/bin/sh\ncase "$2" in\n%Lp) format=%a ;;\n'
                            '%d:%i:%u:%Lp) format=%d:%i:%u:%a ;;\n*) exit 98 ;;\nesac\n'
                            'exec /usr/bin/stat -c "$format" "$3"\n')
            stat.chmod(0o700)
            lifecycle = self.checkout / "scripts/lib/xplanet/lifecycle.zsh"
            lifecycle.write_text(lifecycle.read_text().replace("/usr/bin/stat", shlex.quote(str(stat))))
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

    def test_build_and_package_options(self):
        launcher = self.checkout / "scripts/xplanet.sh"
        for flag in BUILD_FLAGS:
            self.assert_refused([launcher, "install", flag])
            self.assert_refused([launcher, "install", "--homebrew-v2", flag])
            self.assert_refused([launcher, "update", flag])
            self.assert_refused([launcher, "bootstrap", flag], "bootstrap accepts only --defaults")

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

    def test_old_scene_selection_is_refused_and_kept(self):
        launcher = self.checkout / "scripts/xplanet.sh"
        selector = self.checkout / "config/desktop.scene"
        (self.checkout / "config/xplanet.toml").write_text("schema_version = 1\n")
        review = ("--review-toml-handoff", "config/xplanet.toml", "--receipt", "new.json")
        for kind in ("file", "link", "broken link"):
            if kind != "file":
                selector.unlink()
                selector.symlink_to("handoffs/old/scene.conf" if kind == "link" else "missing")
            for command in (("preview",), ("render",), ("start",), ("restart",),
                            ("update",), ("update", "--keep-options"), ("update", "--homebrew-v2"),
                            ("--v2-configurator-context",), ("config", *review)):
                with self.subTest(kind=kind):
                    self.assert_refused([launcher, *command], "config/desktop.scene selects")

    def test_old_scene_selection_is_not_a_fresh_checkout(self):
        config = self.checkout / "config"
        for name in ("xp.conf", "xp.def"):
            (config / name).unlink()
        (self.checkout / ".state/xplanet/renderer.path").unlink()
        for target in (None, "missing"):
            if target:
                (config / "desktop.scene").unlink()
                (config / "desktop.scene").symlink_to(target)
            self.assert_refused([self.checkout / "scripts/xplanet.sh", "install", "--homebrew-v2",
                                 "--defaults"], "before")

    def test_checkout_with_only_a_legacy_configuration(self):
        launcher = self.checkout / "scripts/xplanet.sh"
        for command in (("preview",), ("render",), ("start",), ("restart",), ("earth",),
                        ("update",), ("update", "--keep-options")):
            self.assert_refused([launcher, *command], NO_CONFIGURATION)
        # Without a scene selection or renderer it is still not a fresh checkout.
        (self.checkout / "config/desktop.scene").unlink()
        (self.checkout / ".state/xplanet/renderer.path").unlink()
        self.assert_refused([launcher, "install", "--defaults"], "earlier configuration")

    def test_old_totalmarker_settings(self):
        config = self.checkout / "config/totalmarker.toml"
        runner = [self.checkout / "scripts/run-totalmarker", "--root", self.checkout]
        self.assert_refused([*runner, "--config", "config/totalmarker.ini", "labels"],
                            "INI settings are no longer supported")
        for text, replacement in (
            ('[cloud]\nurl = "https://private.invalid/map"\n', "cloud.custom.url_template"),
            ('CloudPassword = "private.invalid"\n', "password under [cloud.xeric]"),
            ('[legacy]\nQuakeOutput = "private.invalid"\n', "quake.output"),
            ('[quake]\ncheck_interval_seconds = 900\n', "quake.check_interval_minutes"),
            ('[santa]\nenabled = true\noutput = "private.invalid"\n', "Santa feed is gone"),
        ):
            config.write_text(text)
            self.assert_refused([*runner, "--config", "config/totalmarker.toml", "labels"],
                                "is no longer supported", replacement)
