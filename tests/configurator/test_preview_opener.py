"""Open previews with the desktop's file opener, never Linux openvt."""

from pathlib import Path
import unittest
from unittest.mock import patch

from configurator import declarative


class PreviewOpenerTests(unittest.TestCase):
    def test_linux_uses_xdg_open_without_shell(self):
        with (
            patch.object(declarative.sys, "platform", "linux"),
            patch.object(declarative.shutil, "which", return_value="/usr/bin/xdg-open") as which,
            patch.object(declarative.subprocess, "Popen") as launch,
        ):
            self.assertTrue(declarative.open_preview(Path("/tmp/my preview.png")))
        which.assert_called_once_with("xdg-open")
        self.assertEqual(launch.call_args.args[0], ["/usr/bin/xdg-open", "/tmp/my preview.png"])
        self.assertNotIn("shell", launch.call_args.kwargs)

    def test_missing_or_unusable_opener_suggests_the_file_path(self):
        with (
            patch.object(declarative.sys, "platform", "linux"),
            patch.object(declarative.shutil, "which", return_value=None),
            patch.object(declarative.subprocess, "Popen") as launch,
        ):
            self.assertFalse(declarative.open_preview(Path("/tmp/preview.png")))
        launch.assert_not_called()
        with (
            patch.object(declarative.sys, "platform", "darwin"),
            patch.object(declarative.subprocess, "Popen", side_effect=OSError) as launch,
        ):
            self.assertFalse(declarative.open_preview(Path("/tmp/preview.png")))
        self.assertEqual(launch.call_args.args[0], ["/usr/bin/open", "/tmp/preview.png"])
