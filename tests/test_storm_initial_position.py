"""Replay the JTWC Pacific advisory with a newly introduced invest position."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import unittest

from totalmarker.errors import FeedError
from totalmarker.storm_advisory import parse_advisory


FIXTURE = Path(__file__).parent / "fixtures/storm/live-20270101-initial-position"
POSITION = b"THE AREA OF CONVECTION (INVEST 99P) LOCATED NEAR 8.9S 155.4E"


class InitialPositionTests(unittest.TestCase):
    def setUp(self):
        self.raw = (FIXTURE / "abpwweb.txt").read_bytes()
        self.assertIn(POSITION, self.raw)

    def test_live_bulletin_accepts_initial_position(self):
        source = json.loads((FIXTURE / "source.json").read_text())
        self.assertEqual(hashlib.sha256(self.raw).hexdigest(), source["sha256"])
        advisory = parse_advisory(self.raw, "abpw")
        self.assertEqual(advisory.issue_at, datetime(2027, 1, 1, 6, tzinfo=timezone.utc).timestamp())
        self.assertEqual(advisory.valid_until_at, datetime(2027, 1, 2, 6, tzinfo=timezone.utc).timestamp())
        self.assertEqual(
            [(s.id, s.current.lat, s.current.lon, s.current.at) for s in advisory.invests],
            [("SH992027", -8.9, 155.4, advisory.issue_at)],
        )
        self.assertEqual(advisory, parse_advisory(
            self.raw.replace(b") LOCATED NEAR", b") IS NOW LOCATED NEAR"), "abpw"))

    def test_wrapped_initial_position(self):
        original = parse_advisory(self.raw, "abpw")
        raw = self.raw.replace(b") LOCATED NEAR 8.9S", b")\r\nLOCATED NEAR 8.9S")
        self.assertEqual(parse_advisory(raw, "abpw"), original)

    def test_previous_or_unqualified_positions_stay_rejected(self):
        for position in (
            POSITION.replace(b") LOCATED NEAR", b") PREVIOUSLY LOCATED NEAR"),
            b"INVEST 99P LOCATED NEAR 8.9S 155.4E",
            b"MODELS TRACK " + POSITION,
        ):
            with self.subTest(position=position), self.assertRaisesRegex(
                    FeedError, "lacks one explicit current position"):
                parse_advisory(self.raw.replace(POSITION, position), "abpw")

    def test_ambiguous_positions_stay_rejected(self):
        for second in (b"IS NOW LOCATED NEAR 9.1S 155.5E", POSITION):
            raw = self.raw.replace(POSITION, POSITION + b". " + second)
            with self.subTest(second=second), self.assertRaisesRegex(
                    FeedError, "lacks one explicit current position"):
                parse_advisory(raw, "abpw")

    def test_basin_and_coordinate_validation_stay_in_force(self):
        for old, new, error in (
            (b"INVEST 99P", b"INVEST 99W", "basin-valid invest code"),
            (b"8.9S", b"91.0S", "position is out of range"),
            (b"155.4E", b"181.0E", "position is out of range"),
        ):
            with self.subTest(new=new), self.assertRaisesRegex(FeedError, error):
                parse_advisory(self.raw.replace(old, new), "abpw")
