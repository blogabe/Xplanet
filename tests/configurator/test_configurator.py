"""Configurator launcher and private runtime contracts, without Textual."""

from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(Path("/bin/zsh").exists(), "zsh command boundary")
class LauncherTests(unittest.TestCase):
    def test_help_and_noninteractive_config_need_no_dependencies_or_setup(self):
        from tests.support import copy_launcher

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            scripts = root / "scripts"
            scripts.mkdir()
            copy_launcher(scripts / "xplanet.sh")
            shutil.copy2(ROOT / "scripts/run-configurator", scripts / "run-configurator")
            guide = root / "docs/configurator/user-guide.md"
            guide.parent.mkdir(parents=True)
            shutil.copy2(ROOT / "docs/configurator/user-guide.md", guide)
            unexpected = root / "unexpected-runtime"
            runner = scripts / "run-totalmarker"
            runner.write_text("#!/bin/sh\ntouch " + shlex.quote(str(unexpected)) + "\nexit 91\n")
            runner.chmod(0o700)
            environment = {
                "PATH": "/usr/bin:/bin",
                "HOME": str(root),
                "PYTHONDONTWRITEBYTECODE": "1",
            }
            for arguments, status in (
                (["config", "--help"], 0),
                (["config", "--guide"], 0),
                (["config"], 2),
            ):
                with self.subTest(arguments=arguments):
                    done = subprocess.run(
                        [str(scripts / "xplanet.sh"), *arguments],
                        cwd=root,
                        env=environment,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(done.returncode, status, done.stderr)
                    self.assertFalse(
                        unexpected.exists(), "help/non-TTY entry must not invoke a runtime"
                    )
            self.assertIn("interactive terminal", done.stderr)
            for retired in (["config", "--legacy-1.6"], ["config", "--view", "/sample.conf"]):
                with self.subTest(retired=retired):
                    done = subprocess.run(
                        [str(scripts / "xplanet.sh"), *retired],
                        cwd=root,
                        env=environment,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(done.returncode, 2)
                    self.assertIn("xplanet2 --import-legacy", done.stderr)
                    self.assertFalse(unexpected.exists())

    def test_configurator_helper_propagates_result_without_parsing_output(self):
        root = ROOT
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "run-configurator"
            for status, expected in (
                (0, "saved"),
                (3, "cancelled"),
                (4, "unavailable"),
                (9, "failed"),
            ):
                script.write_text("#!/bin/sh\nexit " + str(status) + "\n")
                script.chmod(0o700)
                command = (
                    "script_dir="
                    + shlex.quote(directory)
                    + "; source "
                    + shlex.quote(str(root / "scripts/lib/xplanet/configurator.zsh"))
                    + '; configure_xplanet; print -r -- "$?:$configuration_result"'
                )
                done = subprocess.run(["/bin/zsh", "-c", command], capture_output=True, text=True)
                self.assertEqual(done.stdout.strip(), f"{status}:{expected}")
            script.write_text("#!/bin/sh\nexit 0\n")
            for option, expected in (
                ("--prepare", "prepared"),
                ("--help", "info"),
                ("--guide", "info"),
            ):
                command = (
                    "script_dir="
                    + shlex.quote(directory)
                    + "; source "
                    + shlex.quote(str(root / "scripts/lib/xplanet/configurator.zsh"))
                    + "; configure_xplanet "
                    + option
                    + '; print -r -- "$configuration_result"'
                )
                done = subprocess.run(["/bin/zsh", "-c", command], capture_output=True, text=True)
                self.assertEqual(done.stdout.strip(), expected)


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        (self.root / "scripts/configurator").mkdir(parents=True)
        (self.root / "scripts/configurator/requirements.txt").write_text(
            "textual==8.2.8 --hash=sha256:fixture\n"
        )

    def test_check_missing_runtime_is_read_only(self):
        from configurator.runtime import ready

        self.assertFalse(ready(self.root))
        self.assertFalse((self.root / ".state").exists())

    def test_preparation_is_isolated_hash_checked_and_explicit(self):
        from configurator.runtime import prepare, lock_digest

        with (
            patch("configurator.runtime.venv.EnvBuilder") as builder,
            patch("configurator.runtime.subprocess.run") as run,
        ):
            prepare(self.root)
        args = run.call_args.args[0]
        self.assertIn(str(self.root / ".state/configurator/venv/bin/python"), args)
        self.assertIn("--require-hashes", args)
        self.assertIn("--isolated", args)
        self.assertIn("--no-cache-dir", args)
        self.assertEqual(
            (self.root / ".state/configurator/lock.sha256").read_text().strip(),
            lock_digest(self.root),
        )
        builder.return_value.create.assert_called_once()

    def test_existing_runtime_or_symlink_is_not_replaced(self):
        from configurator.runtime import prepare

        location = self.root / ".state/configurator"
        location.mkdir(parents=True)
        (location / "venv").mkdir()
        with patch("configurator.runtime.subprocess.run") as run, self.assertRaises(ValueError):
            prepare(self.root)
        run.assert_not_called()
        shutil.rmtree(self.root / ".state")
        outside = self.root / "outside"
        outside.mkdir()
        (self.root / ".state").symlink_to(outside)
        with self.assertRaises(ValueError):
            prepare(self.root)
        self.assertEqual(list(outside.iterdir()), [])

    def test_failed_install_has_no_ready_marker(self):
        from configurator.runtime import prepare

        with (
            patch("configurator.runtime.venv.EnvBuilder"),
            patch(
                "configurator.runtime.subprocess.run",
                side_effect=subprocess.CalledProcessError(1, "fixture"),
            ),
        ):
            with self.assertRaises(subprocess.CalledProcessError):
                prepare(self.root)
        self.assertFalse((self.root / ".state/configurator/lock.sha256").exists())

    def test_stale_lock_or_wrong_dependency_version_is_not_ready(self):
        from configurator.runtime import ready, lock_digest

        location = self.root / ".state/configurator"
        location.mkdir(parents=True)
        (location / "lock.sha256").write_text("old")
        self.assertFalse(ready(self.root))
        (location / "lock.sha256").write_text(lock_digest(self.root))
        with patch("configurator.runtime.version", return_value="0.0.0"):
            self.assertFalse(ready(self.root))

    def test_runtime_preparation_refuses_symlink_marker_before_creating_environment(self):
        from configurator.runtime import prepare, ready

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            location = root / ".state/configurator"
            location.mkdir(parents=True)
            outside = root / "keep"
            outside.write_text("keep")
            (location / "lock.sha256").symlink_to(outside)
            with (
                patch("configurator.runtime.venv.EnvBuilder") as builder,
                self.assertRaisesRegex(ValueError, "symlink"),
            ):
                prepare(root)
            builder.assert_not_called()
            self.assertEqual(outside.read_text(), "keep")
            self.assertFalse((location / "venv").exists())
            self.assertFalse(ready(root))
