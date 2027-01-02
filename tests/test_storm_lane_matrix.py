"""Exact comparison to the previous merged parser, including actual track products."""
from dataclasses import asdict
from datetime import datetime
from email.utils import format_datetime
import hashlib
import json

from totalmarker.storm_advisory import parse_advisory
from totalmarker.storm_sources import collect_snapshot, collect_provider, JTWC_RSS
from .support import Sandbox
from .support_storm import FIXTURES, ReceiptPacket, JTWC, formation_fetcher
from .test_storm_promotion import CapturedFetcher
from .test_storm_mislabeled_predecessor import captured as predecessor

BASELINE = json.loads((FIXTURES / "lane-baseline.json").read_text())


def fixture_packet(record):
    at = datetime.fromisoformat(record["at"])
    factory = {"live-20261020": formation_fetcher,
               "live-20261020-promotion": CapturedFetcher,
               "live-20261208-mislabeled-predecessor": predecessor}.get(record["folder"])
    return (factory() if factory else ReceiptPacket(
        FIXTURES / record["folder"], default_date=format_datetime(at, usegmt=True)), at.timestamp())


class HistoricalLaneMatrix(Sandbox):
    def test_every_saved_bulletin_matches_old_ids_positions_and_times(self):
        self.assertEqual(len(BASELINE["bulletins"]), 32)
        for record in BASELINE["bulletins"]:
            with self.subTest(file=record["file"]):
                raw = (FIXTURES / record["file"]).read_bytes()
                self.assertEqual(hashlib.sha256(raw).hexdigest(), record["sha256"])
                result = parse_advisory(raw, record["kind"], now=record["issued_at"] + 1)
                self.assertEqual(result.gaps, ())
                self.assertEqual((result.issued_at, result.valid_until_at),
                                 (record["issued_at"], record["valid_until_at"]))
                self.assertEqual([[s.id, s.current.lat, s.current.lon, s.current.at]
                                  for s in result.invests], record["invests"])

    def test_nine_full_replays_match_exact_storm_and_track_objects(self):
        self.assertEqual(len(BASELINE["packets"]), 9)
        for record in BASELINE["packets"]:
            with self.subTest(packet=record["folder"], quality=record["qualification"]):
                client, at = fixture_packet(record)
                if isinstance(client, ReceiptPacket):
                    client.assert_integrity(self)
                snapshot = collect_snapshot(client, now=at)
                actual = [asdict(s) for s in sorted(snapshot.storms, key=lambda s:s.id)]
                self.assertEqual([s["id"] for s in actual], record["storm_ids"])
                digest = hashlib.sha256(json.dumps(actual, sort_keys=True,
                                                  separators=(",",":")).encode()).hexdigest()
                self.assertEqual(digest, record["storm_sha256"])
                self.assertEqual(snapshot.gaps, ())
                # No formation product body is requested. Each fixed bulletin
                # is requested once even if the RSS links change or disappear.
                for code in ("abpw", "abio"):
                    self.assertEqual(client.calls.count(JTWC+code+"web.txt"), 1)

    def test_incomplete_historical_tcfa_packets_do_not_require_the_alert(self):
        # These packets lack one or both fixed advisories. They prove RSS
        # isolation, not a complete invest result or a complete track replay.
        for folder, at in (("live-20261124-early-reissue", "2026-11-24T01:10:05+00:00"),
                           ("live-20261124-tcfa-reissued", "2026-11-24T04:10:19+00:00")):
            with self.subTest(folder=folder):
                packet = ReceiptPacket(FIXTURES / folder)
                packet.assert_integrity(self)
                snapshot = collect_provider("jtwc", packet, now=datetime.fromisoformat(at).timestamp())
                self.assertEqual(snapshot.storms, ())
                self.assertEqual(packet.calls, [JTWC_RSS])
