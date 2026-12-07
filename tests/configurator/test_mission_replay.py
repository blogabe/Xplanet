"""Offline mission pack and portable player checks."""

import hashlib
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from configurator.mission_replay import MISSION, load_mission, write_player
from tests.support import PROJECT


class MissionReplayTests(unittest.TestCase):
    def test_voyager_has_first_sample_gap_all_chapters_and_verified_finish(self):
        mission = load_mission(PROJECT / MISSION)
        self.assertEqual(len(mission["chapters"]), 7)
        self.assertEqual(len(mission["points"]), 2800)
        first = mission["points"][0][0]
        self.assertLess(mission["chapters"][0]["utc"], first)
        self.assertEqual(mission["chapters"][1]["utc"], first)
        self.assertEqual(mission["chapters"][-1]["utc"], mission["points"][-1][0])
        self.assertEqual(mission["duration"], mission["chapters"][-1]["play_s"])
        self.assertEqual(mission["camera"][-1]["play_s"], mission["duration"])
        self.assertGreater(mission["points"][-1][3], 60)

    def test_build_does_not_overwrite_or_embed_remote_scripts(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "replay.html"
            write_player(PROJECT / MISSION, path)
            text = path.read_text()
            self.assertIn("connect-src 'none'", text)
            self.assertIn("application/json", text)
            self.assertNotIn("<script src=", text)
            self.assertNotIn("<!--MISSION_DATA-->", text)
            with self.assertRaises(FileExistsError):
                write_player(PROJECT / MISSION, path)
            self.assertEqual(path.read_text(), text)

    def test_tampered_samples_and_unbounded_gaps_are_refused(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "mission"
            shutil.copytree(PROJECT / MISSION, folder)
            track = folder / "trajectory.tsv"
            raw = track.read_bytes()
            chunks = raw.splitlines(keepends=True)
            # Make the first gap much larger than the accepted cruise cadence.
            modified = b"".join(chunks[:2] + chunks[20:])
            track.write_bytes(modified)
            with self.assertRaisesRegex(ValueError, "does not match its pin"):
                load_mission(folder)
            manifest = folder / "mission.toml"
            manifest.write_text(
                manifest.read_text().replace(
                    hashlib.sha256(raw).hexdigest(), hashlib.sha256(modified).hexdigest()
                )
            )
            with self.assertRaisesRegex(ValueError, "position or gap"):
                load_mission(folder)
