"""Replay a misfiled southern invest and its independent numbered warning."""
from datetime import datetime, timezone
from io import BytesIO
from zipfile import ZipFile
import hashlib
from pathlib import Path

from totalmarker.errors import FeedError
from totalmarker.features.storm import run
from totalmarker.storm_advisory import parse_advisory
from totalmarker.storm_model import TrackPoint
from totalmarker.storm_sources import collect_snapshot
from .support import Sandbox
from .support_storm import JTWC, ReceiptPacket

CAPTURE = Path(__file__).parent / "fixtures/storm/live-20270102-misfiled-invest"
NOW = datetime(2027, 1, 2, 15, 10, tzinfo=timezone.utc).timestamp()


def captured():
    return ReceiptPacket(CAPTURE, default_date="Sat, 02 Jan 2027 15:10:05 GMT")


def corrected_heading(raw):
    # Synthetic relocation of the same published invest, not a captured update.
    start = raw.index(b"      (1) ", raw.index(b"B. TROPICAL DISTURBANCE SUMMARY:"))
    end = raw.index(b"      (2) NO OTHER SUSPECT AREAS.", start)
    after = end + len(b"      (2) NO OTHER SUSPECT AREAS.")
    start_summary = raw.index(b"B. TROPICAL DISTURBANCE SUMMARY:") + len(b"B. TROPICAL DISTURBANCE SUMMARY:")
    invest = raw[start:end]
    assert b"INVEST 97S" in invest
    south = raw.index(b"2. SOUTH PACIFIC AREA")
    south_start = raw.index(b"      (1) ", raw.index(b"B. TROPICAL DISTURBANCE SUMMARY:", south))
    return (raw[:start_summary] + b" NONE." + raw[after:south_start]
            + invest + raw[south_start:].replace(b"      (1) ", b"      (2) ", 1)
            .replace(b"      (2) NO OTHER SUSPECT AREAS.", b"      (3) NO OTHER SUSPECT AREAS.", 1))


def dissipated_heading(raw):
    # Synthetic complete explicit stand-down using the published prior fix.
    start = raw.index(b"      (1) THE AREA OF CONVECTION (INVEST 97S)")
    end = raw.index(b"      (2) NO OTHER SUSPECT AREAS", start)
    dissipated = (
        b"      (1) THE AREA OF CONVECTION (INVEST 97S) PREVIOUSLY LOCATED NEAR "
        b"12.7S 138.1E HAS DISSIPATED AND IS NO LONGER SUSPECT FOR THE DEVELOPMENT "
        b"OF A SIGNIFICANT TROPICAL CYCLONE IN THE NEXT 24 HOURS.\r\n"
    )
    return raw[:start] + dissipated + raw[end:]


class MisfiledSouthernInvestTests(Sandbox):
    def test_corrected_heading_keeps_identical_invest_and_warning(self):
        packet = captured()
        packet.assert_integrity(self)
        before = collect_snapshot(packet, now=NOW)
        uri = JTWC + "abpwweb.txt"
        packet.payloads[uri] = corrected_heading(packet.payloads[uri])
        after = collect_snapshot(packet, now=NOW)
        self.assertEqual(after, before)
        self.assertEqual({s.id for s in after.storms}, {"SH092027", "SH972027"})
        self.assertEqual(after.gaps, ())

    def test_wrong_basin_or_invalid_position_is_flagged_not_guessed(self):
        raw = corrected_heading(captured().payloads[JTWC + "abpwweb.txt"])
        for old,new in ((b"INVEST 97S",b"INVEST 97W"), (b"INVEST 97S",b"INVEST 97A"),
                        (b"INVEST 97S",b"INVEST 07S"), (b"12.7S 138.1E",b"12.7N 138.1E"),
                        (b"12.7S 138.1E",b"12.7S 100.0E"), (b"12.7S 138.1E",b"12.7S 138.1W"),
                        (b"12.7S 138.1E",b"0.0S 138.1E")):
            with self.subTest(new=new):
                a = parse_advisory(raw.replace(old,new), "abpw", now=NOW)
                self.assertEqual(a.invests, ())
                self.assertTrue(a.gaps)

    def test_dissipation_in_either_heading_preserves_numbered_warning(self):
        for corrected in (False, True):
            with self.subTest(corrected=corrected):
                packet = captured()
                uri = JTWC + "abpwweb.txt"
                raw = dissipated_heading(packet.payloads[uri])
                packet.payloads[uri] = corrected_heading(raw) if corrected else raw
                result = collect_snapshot(packet, now=NOW)
                self.assertEqual([s.id for s in result.storms], ["SH092027"])
                self.assertEqual(result.gaps, ())
                self.assertTrue(result.storms[0].forecast)

    def test_ambiguous_stand_down_never_claims_empty_success(self):
        raw = dissipated_heading(captured().payloads[JTWC + "abpwweb.txt"])
        for old,new in ((b"HAS DISSIPATED",b"MAY DISSIPATE"),
                        (b"12.7S 138.1E",b"12.7S 100.0E"),
                        (b"NEXT 24 HOURS.",b"NEXT 24 HOURS. ANOTHER FIX WAS REPORTED.")):
            with self.subTest(new=new):
                result = parse_advisory(raw.replace(old,new), "abpw", now=NOW)
                self.assertEqual(result.invests, ())
                self.assertTrue(result.gaps)

    def test_same_identity_under_two_suffixes_is_omitted_and_flagged(self):
        packet = captured()
        uri = JTWC + "abpwweb.txt"
        raw = packet.payloads[uri]
        start = raw.index(b"      (1) THE AREA OF CONVECTION (INVEST 97S)")
        stop = raw.index(b"      (2) NO OTHER SUSPECT AREAS", start)
        paragraph = raw[start:stop].replace(b"(1)",b"(2)",1)
        packet.payloads[uri] = raw[:stop]+paragraph+raw[stop:].replace(b"(2) NO OTHER",b"(3) NO OTHER",1)
        result = collect_snapshot(packet, now=NOW)
        self.assertEqual([s.id for s in result.storms], ["SH092027"])
        self.assertTrue(result.gaps)
