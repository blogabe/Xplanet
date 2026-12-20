"""Replay the JTWC Pacific advisory rejected for a typographic range dash."""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import unittest

from totalmarker.errors import FeedError
from totalmarker.storm_advisory import parse_advisory


FIXTURE = Path(__file__).parent / "fixtures/storm/live-20261220-en-dash"
RANGE = "24–48 HOURS".encode()


class AdvisoryEnDashTests(unittest.TestCase):
    def setUp(self):
        self.raw = (FIXTURE / "abpwweb.txt").read_bytes()

    def test_numeric_en_dash_preserves_invests_and_validity(self):
        source = json.loads((FIXTURE / "source.json").read_text())
        self.assertEqual(hashlib.sha256(self.raw).hexdigest(), source["sha256"])
        self.assertIn(RANGE, self.raw)

        advisory = parse_advisory(self.raw, "abpw")
        self.assertEqual(advisory, parse_advisory(self.raw.replace(RANGE, b"24-48 HOURS"), "abpw"))
        self.assertTrue(advisory.reissued)
        self.assertEqual(advisory.issue_at, datetime(2026, 12, 20, 20, tzinfo=timezone.utc).timestamp())
        self.assertEqual(advisory.valid_until_at, datetime(2026, 12, 21, 6, tzinfo=timezone.utc).timestamp())
        self.assertEqual(
            [(s.id, s.current.lat, s.current.lon) for s in advisory.invests],
            [("SH072027", -10.8, -161.4), ("SH942027", -9.2, -149.6)],
        )

    def test_other_non_ascii_stays_rejected(self):
        for value in ("24—48 HOURS".encode(), "24– HOURS".encode(), b"24\xff48 HOURS"):
            with self.subTest(value=value), self.assertRaisesRegex(FeedError, "not ASCII"):
                parse_advisory(self.raw.replace(RANGE, value), "abpw")

    def test_range_dash_does_not_bypass_basin_check(self):
        with self.assertRaisesRegex(FeedError, "basin-valid invest code"):
            parse_advisory(self.raw.replace(b"INVEST 94P", b"INVEST 94W"), "abpw")
