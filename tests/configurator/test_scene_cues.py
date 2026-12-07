"""Authored replay cue tests: preserving the original scene is essential."""

import tomllib
import unittest

from configurator.declarative import DEFAULT_TOML_SOURCE
from configurator.scene_cues import chapters, insert_cue


class CueTests(unittest.TestCase):
    def test_preserves_comments_and_inserts_chronologically(self):
        source = DEFAULT_TOML_SOURCE + "\n# Preserve this note.\n"
        late = insert_cue(
            source, "2024-04-08T18:40:00Z", label="Texas", latitude="31.7367", longitude="-97.3433"
        )
        early = insert_cue(
            late,
            "2024-04-08T18:17:18Z",
            label="Greatest eclipse",
            latitude="25.2867",
            longitude="-104.1383",
        )
        self.assertTrue(early.startswith(source))
        self.assertEqual(
            chapters(early),
            [
                ("2024-04-08T18:17:18Z", "Greatest eclipse"),
                ("2024-04-08T18:40:00Z", "Texas"),
            ],
        )
        self.assertEqual(tomllib.loads(early)["replay"]["camera"][0]["longitude_deg"], -104.1383)
        self.assertEqual(tomllib.loads(source)["camera"], tomllib.loads(early)["camera"])

    def test_reject_duplicate_invalid_and_non_bodyfixed_keyframes(self):
        utc = "2024-04-08T18:17:18Z"
        source = insert_cue(DEFAULT_TOML_SOURCE, utc, label="Original")
        with self.assertRaisesRegex(ValueError, "already"):
            insert_cue(source, utc, label="Duplicate")
        with self.assertRaisesRegex(ValueError, "both"):
            insert_cue(source, utc, latitude="33")
        with self.assertRaisesRegex(ValueError, "Latitude"):
            insert_cue(source, utc, latitude="93", longitude="0")
        with self.assertRaisesRegex(ValueError, "body-fixed"):
            insert_cue('[camera]\nobserver_body="mars"\n', utc, latitude="33", longitude="0")
        with self.assertRaises(ValueError):
            insert_cue(source, "2024-04-08T18:17:60Z", label="Leap second")
