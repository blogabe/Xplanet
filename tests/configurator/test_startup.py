"""The default entry point edits TOML, not legacy .conf/.def views."""

from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from configurator.__main__ import main
from configurator.renderer_discovery import default_authored_context


class StartupTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        (self.root / "config").mkdir()
        self.starter = self.root / "config/configurator-start.scene.toml"
        self.renderer = self.root / "xplanet2"
        self.renderer.touch()
        self.renderer.chmod(0o700)

    def context(self, mode, scene=None, stderr=""):
        (self.root / "config/launcher.toml").touch()
        result = subprocess.CompletedProcess(
            [], 0, f"{self.renderer}\n{mode}\n" + (f"{scene}\n" if scene else ""), stderr
        )
        return patch("configurator.renderer_discovery.subprocess.run", return_value=result)

    def test_stock_opens_local_starter_and_uses_bound_v2_renderer(self):
        with self.context("stock") as query:
            scene, renderer, note = default_authored_context(self.root)
        self.assertEqual(scene, self.starter)
        self.assertEqual(renderer, str(self.renderer))
        self.assertIn("stock scene stays unchanged", note)
        self.assertEqual(query.call_args.args[0][-1], "--v2-configurator-context")
        self.assertFalse(self.starter.exists())
        self.assertFalse((self.root / ".state").exists())

    def test_configured_scene_uses_its_own_asset_root_and_reports_reactive_base(self):
        scene = self.root / "scene.toml"
        with self.context("reactive", scene):
            self.assertEqual(default_authored_context(self.root)[:2], (scene, str(self.renderer)))
            self.assertIn("reactive policy", default_authored_context(self.root)[2])

    def test_recovery_is_explicit_and_keeps_the_configured_renderer(self):
        scene = self.root / "config/xplanet.toml"
        with self.context(
            "recovery", scene, "xplanet recovery: The renderer or the reviewed scene changed.\n"
        ):
            draft, renderer, note = default_authored_context(self.root)
        self.assertEqual((draft, renderer), (scene, str(self.renderer)))
        self.assertIn("left in place", note)
        self.assertIn("The renderer or the reviewed scene changed.", note)
        self.assertIn("not the selected scene", note)
        self.assertIn("--project-root", note)
        self.assertIn("config --show-toml-selection", note)

    def test_context_timeout_handles_partial_stderr(self):
        (self.root / "config/launcher.toml").touch()
        with (
            patch(
                "configurator.renderer_discovery.subprocess.run",
                side_effect=subprocess.TimeoutExpired(
                    ["xplanet.sh"], 8, stderr=b"xplanet.sh: policy reader delayed\n"
                ),
            ),
            self.assertRaisesRegex(ValueError, "policy reader delayed"),
        ):
            default_authored_context(self.root)

    def test_stale_or_invalid_policy_does_not_silently_fall_back(self):
        (self.root / "config/launcher.toml").touch()
        with (
            patch(
                "configurator.renderer_discovery.subprocess.run",
                side_effect=subprocess.CalledProcessError(
                    2, [], stderr="xplanet.sh: TOML selection could not be verified\n"
                ),
            ),
            patch(
                "configurator.renderer_discovery.shutil.which",
                side_effect=AssertionError("unexpected fallback"),
            ),
            self.assertRaisesRegex(ValueError, "selection could not be verified"),
        ):
            default_authored_context(self.root)
        with self.context("project", self.root.parent / "outside.toml"):
            with self.assertRaisesRegex(ValueError, "not inside this checkout"):
                default_authored_context(self.root)

    def test_bare_main_enters_toml_editor_not_legacy_workspace(self):
        editor = Mock(return_value=3)
        with (
            patch.object(sys, "argv", ["configurator", "--root", str(self.root)]),
            patch.object(sys.stdin, "isatty", return_value=True),
            patch.object(sys.stdout, "isatty", return_value=True),
            patch.dict(
                sys.modules,
                {
                    "configurator.declarative_ui": SimpleNamespace(run_editor=editor),
                    "configurator.app": None,
                },
            ),
            self.context("stock"),
        ):
            self.assertEqual(main(), 3)
        editor.assert_called_once()
        self.assertEqual(editor.call_args.args[:2], (self.starter, str(self.renderer)))
        self.assertEqual(editor.call_args.kwargs["project_root"], self.root)

    def test_retired_mode_is_refused_before_loading_editor(self):
        with (
            patch.object(sys, "argv", ["configurator", "--legacy-1.6", "--scene", "test.toml"]),
            patch("sys.stderr"),
            self.assertRaises(SystemExit) as stopped,
        ):
            main()
        self.assertEqual(stopped.exception.code, 2)
