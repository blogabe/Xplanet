"""Accept the exact observed alternative stand-down wording, not ambiguity."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import unittest

from totalmarker.errors import FeedError
from totalmarker.features.storm import run
from totalmarker.storm_advisory import parse_advisory
from totalmarker.storm_sources import collect_snapshot
from .support import Sandbox
from .support_storm import JTWC, formation_fetcher
from .test_storm_cancellation import NOW, dissipated_packet

FIXTURE = Path(__file__).parent / "fixtures/storm/live-20261224-dissipated"
OLD = b"IS NO LONGER SUSPECT"
NEW = b"IS NOT SUSPECT"


class DissipatedWordingTests(unittest.TestCase):
    def setUp(self):
        self.raw = (FIXTURE / "abpwweb.txt").read_bytes()

    def test_actual_rejected_advisory(self):
        source = json.loads((FIXTURE / "source.json").read_bytes())
        self.assertEqual((len(self.raw), hashlib.sha256(self.raw).hexdigest()),
                         (source["bytes"], source["sha256"]))
        self.assertIn(NEW, self.raw)
        advisory = parse_advisory(self.raw, "abpw")
        self.assertEqual(advisory, parse_advisory(self.raw.replace(NEW, OLD), "abpw"))
        self.assertTrue(advisory.reissued)
        self.assertEqual(advisory.issue_at,
                         datetime(2026, 12, 24, tzinfo=timezone.utc).timestamp())
        self.assertEqual(advisory.valid_until_at,
                         datetime(2026, 12, 24, 6, tzinfo=timezone.utc).timestamp())
        south = advisory.areas[1]
        self.assertEqual(south.warned_codes, ("08P",))
        self.assertEqual(south.invests, ())
        self.assertEqual([(s.identity, s.code) for s in south.dissipated],
                         [("SH952027", "95P")])

    def test_ambiguous_or_contradictory_wording_stays_rejected(self):
        for changed in (
            self.raw.replace(NEW, b"IS SUSPECT"),
            self.raw.replace(NEW, b"IS NOT CURRENTLY SUSPECT"),
            self.raw.replace(b"HAS DISSIPATED", b"HAS WEAKENED"),
            self.raw.replace(b"13.2S 138.7E", b"93.2S 138.7E"),
            self.raw.replace(b"INVEST 95P", b"INVEST 95W"),
            self.raw.replace(b"NEXT 24 HOURS.", b"NEXT 24 HOURS. IS NOW LOCATED NEAR 13.2S 138.7E."),
        ):
            with self.subTest(changed=changed[-400:]), self.assertRaises(FeedError):
                parse_advisory(changed, "abpw")


class DissipatedPublicationTests(Sandbox):
    def test_alternative_wording_retires_only_invest_in_shared_snapshot_and_publication(self):
        old = dissipated_packet()
        packet = dissipated_packet()
        url = JTWC + "abioweb.txt"
        self.assertIn(OLD, packet.payloads[url])
        packet.payloads[url] = packet.payloads[url].replace(OLD, NEW)
        expected = collect_snapshot(old, now=NOW).storms
        self.assertEqual(collect_snapshot(packet, now=NOW).storms, expected)
        self.assertTrue(expected)
        settings = self.config("StormCheckIntervalSeconds=0\n")
        first = run(self.fs, settings, fetcher=formation_fetcher(), now=NOW)
        self.assertEqual((first.outcome, first.count), ("changed", len(expected) + 1))
        self.assertIn("Invest 93S", self.fs.read(settings.storm.marker).decode())
        result = run(self.fs, settings, fetcher=packet, now=NOW + 1)
        self.assertEqual((result.outcome, result.count), ("changed", len(expected)), result.message)
        self.assertNotIn("Invest 93S", self.fs.read(settings.storm.marker).decode())
