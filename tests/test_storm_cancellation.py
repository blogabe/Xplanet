"""Offline cancellation regressions for active and explicitly dissipated invests."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from totalmarker.errors import FeedError
from totalmarker.features.storm import run
from totalmarker.storm_advisory import parse_advisory
from totalmarker.storm_sources import (
    _parse_jtwc_formation_product, collect_snapshot, parse_jtwc_formation_alert,
)
from .support import Sandbox
from .support_storm import JTWC, formation_fetcher

CAPTURE = Path(__file__).parent / 'fixtures/storm/live-20261119-cancellation'
NOW = datetime(2026, 10, 20, 6, 5, tzinfo=timezone.utc).timestamp()


def cancelled_packet():
    packet = formation_fetcher()
    url = JTWC + 'sh9327web.txt'
    raw = packet.payloads[url]
    raw = raw.replace(b'(INVEST 93S)//', b'(INVEST 93S) CANCELLATION//')
    raw = raw.replace(b'RMKS/', b'RMKS/\nTHIS CANCELS REF A. ', 1)
    packet.payloads[url] = raw
    return packet


def basin_clear_packet(*, at=b'200600', cancelled=True, summary=b' NONE.\r\n'):
    packet = cancelled_packet() if cancelled else formation_fetcher()
    url = JTWC + 'abioweb.txt'
    raw = packet.payloads[url]
    start = raw.index(b'B. TROPICAL DISTURBANCE SUMMARY:',
                      raw.index(b'2. SOUTH INDIAN OCEAN AREA'))
    start += len(b'B. TROPICAL DISTURBANCE SUMMARY:')
    end = raw.index(b'   C. SUBTROPICAL SYSTEM SUMMARY:', start)
    packet.payloads[url] = (raw[:start] + summary + raw[end:]).replace(
        b'192000', at, 2)
    return packet


def dissipated_packet(*, cancelled=True, code='93S'):
    packet = cancelled_packet() if cancelled else formation_fetcher()
    url = JTWC + 'abioweb.txt'
    raw = packet.payloads[url]
    start = raw.index(b'      (1) THE AREA OF CONVECTION')
    end = raw.index(b'      (2) NO OTHER SUSPECT AREAS', start)
    # Minimal stand-down, with an explicitly previous fix different from the alert.
    packet.payloads[url] = (raw[:start] + (
        f'      (1) THE AREA OF CONVECTION (INVEST {code}) PREVIOUSLY LOCATED NEAR\n'
        '3.2S 57.1E HAS DISSIPATED AND IS NO LONGER SUSPECT FOR THE DEVELOPMENT\n'
        'OF A SIGNIFICANT TROPICAL CYCLONE IN THE NEXT 24 HOURS.\n'
    ).encode() + raw[end:])
    return packet


class CancellationTests(Sandbox):
    def test_authentic_cancellation_and_advisory_bytes_and_fix(self):
        for record in json.loads((CAPTURE / 'sources.json').read_text())['responses']:
            raw = (CAPTURE / record['file']).read_bytes()
            self.assertEqual((len(raw), hashlib.sha256(raw).hexdigest()),
                             (record['bytes'], record['sha256']))
        raw = (CAPTURE / 'sh9627web.txt').read_bytes()
        at = datetime(2026, 11, 19, tzinfo=timezone.utc).timestamp()
        point, code, cancelled = _parse_jtwc_formation_product(raw, 'SH962027', at)
        self.assertEqual((point.lat, point.lon, code, cancelled), (-5.6, 90.2, '96S', True))
        with self.assertRaisesRegex(FeedError, 'is cancelled'):
            parse_jtwc_formation_alert(raw, 'SH962027', at)
        advisory_raw = (CAPTURE / 'abioweb.txt').read_bytes()
        self.assertIn(b'87NOV26', advisory_raw)  # Unused provider narrative typo.
        advisory = parse_advisory(advisory_raw, 'abio')
        invest = next(s for s in advisory.invests if s.id == 'SH962027')
        self.assertEqual(invest.current, point)

    def test_cancellation_requires_unambiguous_identity_date_and_position(self):
        raw = (CAPTURE / 'sh9627web.txt').read_bytes()
        at = datetime(2026, 11, 19, tzinfo=timezone.utc).timestamp()
        for changed in (
            raw.replace(b'CANCELLATION', b'EXPIRED'),
            raw.replace(b'THIS CANCELS REF A', b'THIS EXTENDS REF A'),
            raw.replace(b' CANCELLATION', b''),
            raw.replace(b'(INVEST 96S)', b'(INVEST 95S)', 1),
            raw.replace(b'181800', b'881800', 1),
            raw.replace(b'LOCATED NEAR 5.6S', b'LOCATED NEAR 95.6S'),
            raw + b'\nIS NOW LOCATED NEAR 5.6S 90.2E\n',
        ):
            with self.subTest(changed=changed[:150]):
                with self.assertRaises(FeedError):
                    _parse_jtwc_formation_product(changed, 'SH962027', at)

    def test_cancelled_alert_keeps_independent_invest_without_track(self):
        packet = cancelled_packet()
        snapshot = collect_snapshot(packet, now=NOW)
        invest = next(s for s in snapshot.storms if s.id == 'SH932027')
        self.assertEqual((invest.name, invest.current.lat, invest.current.lon),
                         ('Invest 93S', -3.9, 55.5))
        self.assertEqual((invest.history, invest.forecast, invest.forecast_status),
                         ((), (), 'not_issued'))
        self.assertFalse(any(url.endswith('sh9327.kmz') for url in packet.calls))

    def test_newer_advisory_remains_authoritative_after_cancellation(self):
        packet = cancelled_packet()
        url = JTWC + 'abioweb.txt'
        packet.payloads[url] = (packet.payloads[url]
            .replace(b'ABIO10 PGTW 192000', b'ABIO10 PGTW 200600')
            .replace(b'REISSUED/192000Z-201800ZOCT2026',
                     b'REISSUED/200600Z-210600ZOCT2026')
            .replace(b'IS NOW LOCATED NEAR 3.9S', b'IS NOW LOCATED NEAR 4.0S'))
        snapshot = collect_snapshot(packet, now=NOW)
        invest = next(s for s in snapshot.storms if s.id == 'SH932027')
        self.assertEqual(invest.current.lat, -4.0)
        self.assertEqual(invest.current.at, NOW - 300)
        self.assertEqual((invest.history, invest.forecast), ((), ()))

    def test_residual_cancellation_with_newer_explicit_basin_all_clear(self):
        earlier = collect_snapshot(cancelled_packet(), now=NOW)
        expected = tuple(s for s in earlier.storms if s.id != 'SH932027')
        self.assertTrue(expected)
        packet = basin_clear_packet()
        self.assertEqual(collect_snapshot(packet, now=NOW).storms, expected)
        self.assertFalse(any(url.endswith('sh9327.kmz') for url in packet.calls))

        settings = self.config('StormCheckIntervalSeconds=0\n')
        self.assertEqual(run(self.fs, settings, fetcher=cancelled_packet(),
                             now=NOW).outcome, 'changed')
        self.assertIn('Invest 93S', self.fs.read(settings.storm.marker).decode())
        result = run(self.fs, settings, fetcher=packet, now=NOW + 1)
        self.assertEqual((result.outcome, result.count), ('changed', len(expected)),
                         result.message)
        self.assertNotIn('Invest 93S', self.fs.read(settings.storm.marker).decode())

    def test_only_current_explicit_clearance_for_the_right_basin_can_retire(self):
        # The adjacent S. Pacific has an explicit NONE but cannot clear 93S.
        for name, packet in (
            ('active alert', basin_clear_packet(cancelled=False)),
            ('simultaneous', basin_clear_packet(at=b'192000')),
            ('older', basin_clear_packet(at=b'191900')),
            ('not yet issued', basin_clear_packet(at=b'200630')),
            ('wrong basin / implicit empty', basin_clear_packet(
                summary=b'\r\n      (1) NO OTHER SUSPECT AREAS.\r\n')),
            ('other active invest', basin_clear_packet(
                summary=b'\r\n      (1) THE AREA OF CONVECTION (INVEST 94S) '
                        b'IS NOW LOCATED NEAR 3.9S 55.5E.\r\n')),
        ):
            with self.subTest(case=name):
                with self.assertRaisesRegex(FeedError, 'has no active advisory invest'):
                    collect_snapshot(packet, now=NOW)

    def test_cancellation_and_explicit_dissipation_remove_only_that_invest(self):
        packet = dissipated_packet()
        previously_active = collect_snapshot(cancelled_packet(), now=NOW)
        others = tuple(storm for storm in previously_active.storms if storm.id != 'SH932027')
        self.assertTrue(others)
        self.assertEqual(collect_snapshot(packet, now=NOW).storms, others)
        self.assertFalse(any(url.endswith('sh9327.kmz') for url in packet.calls))

        settings = self.config('StormCheckIntervalSeconds=0\n')
        first = run(self.fs, settings, fetcher=formation_fetcher(), now=NOW)
        self.assertEqual((first.outcome, first.count), ('changed', len(others) + 1), first.message)
        self.assertIn('Invest 93S', self.fs.read(settings.storm.marker).decode())
        result = run(self.fs, settings, fetcher=packet, now=NOW + 1)
        self.assertEqual((result.outcome, result.count), ('changed', len(others)), result.message)
        self.assertNotIn('Invest 93S', self.fs.read(settings.storm.marker).decode())

    def test_dissipation_cannot_override_an_active_alert_or_the_wrong_identity(self):
        for packet, error in (
            (dissipated_packet(cancelled=False), 'dissipated but its formation alert is active'),
            (dissipated_packet(code='94S'), 'has no active advisory invest'),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(FeedError, error):
                collect_snapshot(packet, now=NOW)

    def test_dissipation_must_not_predate_cancellation(self):
        packet = dissipated_packet()
        url = JTWC + 'sh9327web.txt'
        packet.payloads[url] = packet.payloads[url].replace(b'PGTW 192000', b'PGTW 200000', 1)
        with self.assertRaisesRegex(FeedError, 'is newer than ABIO advisory dissipation'):
            collect_snapshot(packet, now=NOW)

    def test_conflicting_advisory_fixes_cannot_corroborate_dissipation(self):
        packet = dissipated_packet()
        url = JTWC + 'abpwweb.txt'
        raw = packet.payloads[url]
        start = raw.index(b'2. SOUTH PACIFIC AREA')
        packet.payloads[url] = raw[:start] + raw[start:].replace(
            b'B. TROPICAL DISTURBANCE SUMMARY: NONE.',
            b'B. TROPICAL DISTURBANCE SUMMARY:\n'
            b'      (1) THE AREA OF CONVECTION (INVEST 93P) IS NOW LOCATED NEAR 3.9S 55.5E.',
            1,
        )
        self.assertNotEqual(packet.payloads[url], raw)
        with self.assertRaisesRegex(FeedError, 'matches both active and dissipated advisory invests'):
            collect_snapshot(packet, now=NOW)

    def test_contradiction_or_stale_cancellation_preserves_publication(self):
        settings = self.config('StormCheckIntervalSeconds=0\n')
        self.assertEqual(run(self.fs, settings, fetcher=cancelled_packet(),
                             now=NOW).outcome, 'changed')
        paths = (settings.storm.marker, settings.storm.arc)
        previous = [self.fs.read(path) for path in paths]
        for failure in ('position', 'missing_invest', 'newer_alert', 'stale'):
            packet = cancelled_packet()
            url = JTWC + 'sh9327web.txt'
            if failure == 'position':
                packet.payloads[url] = packet.payloads[url].replace(
                    b'IS NOW LOCATED NEAR 3.9S', b'IS NOW LOCATED NEAR 4.9S')
            elif failure == 'missing_invest':
                url = JTWC + 'abioweb.txt'
                packet.payloads[url] = packet.payloads[url].replace(b'INVEST 93S', b'INVEST 94S')
            elif failure == 'newer_alert':
                packet.payloads[url] = packet.payloads[url].replace(b'PGTW 192000', b'PGTW 200000')
            at = NOW + (48 * 3600 if failure == 'stale' else 1)
            with self.subTest(failure=failure):
                result = run(self.fs, settings, fetcher=packet, now=at)
                self.assertEqual(result.outcome, 'failed', result.message)
                if failure == "stale":
                    self.assertEqual(result.count, 0)
                    self.assertTrue(all(len(self.fs.read(path).splitlines()) <= 4 for path in paths))
                else:
                    self.assertEqual([self.fs.read(path) for path in paths], previous)
