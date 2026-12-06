"""Authentic Dec 6 corrected TCFA, replayed without provider requests."""
from datetime import datetime, timezone
from pathlib import Path

from totalmarker.errors import FeedError
from totalmarker.features.storm import run
from totalmarker.storm_sources import collect_snapshot, parse_jtwc_formation_alert
from .support import Sandbox
from .support_storm import ReceiptPacket, JTWC

FIXTURE = Path(__file__).parent / 'fixtures/storm/live-20261206-corrected-tcfa'
NOW = datetime(2026, 12, 6, 8, 18, tzinfo=timezone.utc).timestamp()
URL = JTWC + 'wp9226web.txt'


class CorrectedFormationAlertTests(Sandbox):
    def test_authentic_corrected_alert_and_complete_snapshot(self):
        packet = ReceiptPacket(FIXTURE)
        packet.assert_integrity(self)
        fix, code = parse_jtwc_formation_alert(packet.payloads[URL], 'WP922026', NOW)
        self.assertEqual((fix.at, fix.lat, fix.lon, code),
                         (datetime(2026, 12, 6, 3, 30, tzinfo=timezone.utc).timestamp(),
                          13.2, 111.6, '92W'))
        snapshot = collect_snapshot(packet, now=NOW)
        self.assertEqual({s.id for s in snapshot.storms},
                         {'WP922026', 'SH052027', 'IO932026'})
        invest = next(s for s in snapshot.storms if s.id == 'WP922026')
        self.assertEqual((invest.current.lat, invest.current.lon), (13.2, 111.6))
        self.assertEqual((invest.history, invest.forecast, invest.forecast_status),
                         ((), (), 'not_issued'))

    def test_correction_needs_matching_markers_and_all_existing_guards(self):
        raw = ReceiptPacket(FIXTURE).payloads[URL]
        variants = [
            raw.replace(b' CORRECTED//', b'//'),
            raw.replace(b'060330 COR', b'060330'),
            raw.replace(b' CORRECTED//', b' REISSUED//'),
            raw.replace(b'060330 COR', b'060330 XYZ'),
            raw.replace(b'INVEST 92W', b'INVEST 91W'),
            raw.replace(b'060330 COR', b'880330 COR'),
            raw.replace(b'RMKS/', b'RMKS/THIS CANCELS REF A.\r\n'),
            raw + b'\r\nIS NOW LOCATED NEAR 13.2N 111.6E\r\n',
        ]
        for body in variants:
            with self.subTest(body=body[:100]):
                with self.assertRaises(FeedError):
                    parse_jtwc_formation_alert(body, 'WP922026', NOW)
        with self.assertRaises(FeedError):
            parse_jtwc_formation_alert(raw, 'WP922025', NOW)

    def test_successful_publication_then_bad_correction_retains_last_good(self):
        settings = self.config('StormCheckIntervalSeconds=0\n')
        result = run(self.fs, settings, fetcher=ReceiptPacket(FIXTURE), now=NOW)
        self.assertEqual((result.outcome, result.count), ('changed', 3), result.message)
        paths = (settings.storm.marker, settings.storm.arc, settings.labels)
        before = tuple(self.fs.read(p) for p in paths)
        self.assertIn(b'Invest 92W', before[0])
        self.assertNotIn(b'Invest 92W', before[1])
        bad = ReceiptPacket(FIXTURE)
        bad.payloads[URL] = bad.payloads[URL].replace(b'060330 COR', b'060330')
        failed = run(self.fs, settings, fetcher=bad, now=NOW + 1)
        self.assertEqual(failed.outcome, 'failed')
        self.assertEqual(failed.successful_at, NOW)
        self.assertEqual(tuple(self.fs.read(p) for p in paths),
                         (*before[:2], before[2].replace(b'color=Green', b'color=Red')))
