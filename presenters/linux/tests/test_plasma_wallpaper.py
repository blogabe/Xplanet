import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from plasma_wallpaper import ADDRESS, Picture, Plasma, Refusal


ACTIVITY = "01234567-89ab-4cde-8fab-0123456789ab"
PICTURE = "org.kde.image"


def reply(image, plugin=PICTURE):
    return subprocess.CompletedProcess([], 0, stdout=json.dumps({
        "activity": ACTIVITY, "desktop": 1, "plugin": plugin, "image": image,
    }))


def live(image):
    return subprocess.CompletedProcess([], 0, stdout=f"FillMode: 2\nImage: {image}\n")


class PlasmaTests(unittest.TestCase):
    @patch("plasma_wallpaper.subprocess.run", return_value=reply(""))
    def test_probe_is_read_only_and_single_screen(self, run):
        self.assertEqual(Plasma("qdbus6").read().image, "")
        argv = run.call_args.args[0]
        self.assertEqual(argv[1:-1], ADDRESS)
        self.assertIn("screenCount !== 1", argv[-1])
        self.assertNotIn("writeConfig", argv[-1])
        self.assertEqual(run.call_args.kwargs["timeout"], 5)

    def test_rejects_bad_reply(self):
        for invalid in ["", "null", "{}", json.dumps({
            "activity": ACTIVITY, "desktop": True, "plugin": PICTURE, "image": "",
        })]:
            with self.subTest(invalid=invalid), self.assertRaises(Refusal):
                Picture.parse(invalid)

    @patch("plasma_wallpaper.subprocess.run")
    def test_refuses_other_plugins_before_dbus(self, run):
        for previous in [
            Picture(ACTIVITY, 1, "org.kde.slideshow", "file:///somewhere"),
        ]:
            with self.assertRaises(Refusal):
                Plasma("qdbus6").replace(previous, Path("/unused"))
        run.assert_not_called()

    @patch("plasma_wallpaper.subprocess.run")
    def test_guarded_write_rechecks_and_reads_back(self, run):
        with tempfile.TemporaryDirectory() as tmp:
            candidate = Path(tmp) / 'one "frame".png'
            candidate.touch()
            uri = candidate.as_uri()
            state = Picture(ACTIVITY, 1, PICTURE, 'file:///old"image.png')
            run.side_effect = [live(state.image), reply(uri), reply(uri), live(uri)]
            result = Plasma("qdbus6").replace(state, candidate)
            self.assertEqual(result.image, uri)
            self.assertEqual(run.call_count, 4)
            script = run.call_args_list[1].args[0][-1]
            self.assertIn(json.dumps(state.image), script)
            self.assertIn(json.dumps(uri), script)
            self.assertLess(script.index("wallpaper changed before apply"),
                            script.index("writeConfig"))
            self.assertNotIn("writeConfig", run.call_args_list[2].args[0][-1])

    @patch("plasma_wallpaper.subprocess.run")
    def test_refuses_wrong_readback(self, run):
        with tempfile.TemporaryDirectory() as tmp:
            candidate = Path(tmp) / "frame.png"
            candidate.touch()
            run.side_effect = [live("file:///old"), reply(candidate.as_uri()), reply("file:///different")]
            with self.assertRaisesRegex(Refusal, "did not confirm"):
                Plasma("qdbus6").replace(Picture(ACTIVITY, 1, PICTURE, "file:///old"),
                                          candidate)

    @patch("plasma_wallpaper.subprocess.run")
    def test_theme_default_round_trip(self, run):
        with tempfile.TemporaryDirectory() as tmp:
            candidate = Path(tmp) / "frame.png"
            candidate.touch()
            uri = candidate.as_uri()
            original = Picture(ACTIVITY, 1, PICTURE, "")
            run.side_effect = [
                live(""), reply(uri), reply(uri), live(uri),
                live(uri), reply(""), reply(""), live(""),
            ]
            shell = Plasma("qdbus6")
            self.assertEqual(shell.restore(shell.replace(original, candidate), original), original)
            self.assertIn('writeConfig("Image", "")', run.call_args_list[5].args[0][-1])

    @patch("plasma_wallpaper.subprocess.run", return_value=live("file:///changed"))
    def test_refuses_live_and_stored_disagreement(self, run):
        with tempfile.TemporaryDirectory() as tmp:
            candidate = Path(tmp) / "frame.png"
            candidate.touch()
            with self.assertRaisesRegex(Refusal, "live wallpaper differs"):
                Plasma("qdbus6").replace(Picture(ACTIVITY, 1, PICTURE, ""), candidate)
        self.assertEqual(run.call_count, 1)


if __name__ == "__main__":
    unittest.main()
