"""Replay a misfiled southern invest and its independent numbered warning."""
from datetime import datetime, timezone
from io import BytesIO
from zipfile import ZipFile
import hashlib
from pathlib import Path
from unittest.mock import patch

from totalmarker.errors import FeedError
from totalmarker.features.storm import run
from totalmarker.storm_advisory import parse_advisory
from totalmarker.storm_model import TrackPoint
from totalmarker.storm_sources import (FormationAlert, collect_snapshot, _reconcile_jtwc)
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
    def test_early_advisory_retains_explicit_southern_identities(self):
        packet = captured()
        record = packet.manifest["earlier_advisory"]
        raw = (CAPTURE / record["file"]).read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), record["sha256"])
        advisory = parse_advisory(raw, "abpw")
        self.assertEqual([(s.id, s.name, s.current.lat, s.current.lon)
                          for s in advisory.invests],
                         [("SH972027", "Invest 97S", -12.4, 138.0),
                          ("SH992027", "Invest 99P", -11.5, 152.7)])
        self.assertEqual(advisory.areas[0].group, "jtwc_west")
        self.assertEqual(advisory.areas[1].group, "jtwc_south")

    def test_corrected_heading_preserves_early_advisory_invests(self):
        raw = (CAPTURE / "abpw-0900.txt").read_bytes()
        before = parse_advisory(raw, "abpw")
        after = parse_advisory(corrected_heading(raw), "abpw")
        self.assertTrue(after.areas[0].disturbance_none)
        self.assertEqual(after.areas[0].invests, ())
        self.assertEqual(after.areas[1].invests, before.invests)
        self.assertEqual(after.position_at, before.position_at)

    def test_corrected_heading_retains_full_numbered_warning_and_coverage(self):
        packet = captured()
        before = collect_snapshot(packet, now=NOW)
        uri = JTWC + "abpwweb.txt"
        packet.payloads[uri] = corrected_heading(packet.payloads[uri])
        with patch("totalmarker.storm_sources._reconcile_jtwc", wraps=_reconcile_jtwc) as check:
            after = collect_snapshot(packet, now=NOW)
        self.assertEqual(after, before)
        self.assertEqual(set(s.id for s in after.storms), {"SH092027", "SH972027"})
        # The actual north all-clear can be trusted after the heading is
        # corrected; the active S invest still blocks an S all-clear.
        all_clear = check.call_args.args[-1]
        self.assertIn("W", all_clear)
        self.assertNotIn("S", all_clear)
        settings = self.config("StormCheckIntervalSeconds=0\n")
        result = run(self.fs, settings, fetcher=packet, now=NOW)
        self.assertEqual((result.outcome, result.count), ("changed", 2), result.message)

    def test_corrected_heading_does_not_relax_geography_or_other_suffixes(self):
        raw = corrected_heading(captured().payloads[JTWC + "abpwweb.txt"])
        for old, new in (
            (b"INVEST 97S", b"INVEST 97W"),
            (b"INVEST 97S", b"INVEST 97A"),
            (b"INVEST 97S", b"INVEST 07S"),
            (b"12.7S 138.1E", b"12.7N 138.1E"),
            (b"12.7S 138.1E", b"12.7S 100.0E"),
            (b"12.7S 138.1E", b"12.7S 138.1W"),
            (b"12.7S 138.1E", b"0.0S 138.1E"),
        ):
            with self.subTest(new=new), self.assertRaisesRegex(FeedError, "basin-valid invest code"):
                parse_advisory(raw.replace(old, new), "abpw")

    def test_rule_is_not_a_specific_invest_or_calendar_year(self):
        raw = (CAPTURE / "abpw-0900.txt").read_bytes()
        raw = raw.replace(b"INVEST 97S", b"INVEST 98S").replace(b"JAN2027", b"JUL2027")
        advisory = parse_advisory(raw, "abpw")
        self.assertEqual([s.id for s in advisory.invests], ["SH982028", "SH992028"])
        self.assertEqual(advisory.invests[0].current.at, advisory.position_at)

    def test_actual_promoted_warning_packet_publishes_both_storms(self):
        packet = captured()
        packet.assert_integrity(self)
        record = next(r for r in packet.records if r["file"] == "sh0927.kmz")
        with ZipFile(BytesIO(packet.payloads[record["url"]])) as archive:
            self.assertEqual(hashlib.sha256(archive.read("doc.kml")).hexdigest(),
                             record["doc_kml_sha256"])
        advisory = parse_advisory(packet.payloads[JTWC + "abpwweb.txt"], "abpw")
        self.assertEqual(advisory.areas[1].promotions, (("99P", "09P"),))
        snapshot = collect_snapshot(packet, now=NOW)
        actual = {s.id: s for s in snapshot.storms}
        self.assertEqual(set(actual), {"SH092027", "SH972027"})
        invest = actual["SH972027"]
        self.assertEqual((invest.name, invest.current.lat, invest.current.lon),
                         ("Invest 97S", -12.7, 138.1))
        self.assertEqual((invest.history, invest.forecast, invest.forecast_base,
                          invest.forecast_status), ((), (), None, "not_issued"))
        self.assertEqual(actual["SH092027"].forecast_status, "issued")
        self.assertTrue(actual["SH092027"].forecast)
        self.assertTrue(snapshot.complete)
        self.assertEqual(set(dict(snapshot.source_times)),
                         {"nhc", "jtwc_west", "jtwc_indian", "jtwc_south"})
        settings = self.config("StormCheckIntervalSeconds=0\n")
        result = run(self.fs, settings, fetcher=captured(), now=NOW)
        self.assertEqual((result.outcome, result.count), ("changed", 2), result.message)
        marker, arc = self.fs.read(settings.storm.marker), self.fs.read(settings.storm.arc)
        self.assertIn(b'"Invest 97S"', marker)
        self.assertIn(b'"Nine"', marker)
        self.assertNotIn(b"99P", marker + arc)
        self.assertNotIn(b"-12.70  138.10", arc)

    def test_displaced_active_suffix_cannot_supply_a_regional_all_clear(self):
        with patch("totalmarker.storm_sources._reconcile_jtwc", wraps=_reconcile_jtwc) as check:
            collect_snapshot(captured(), now=NOW)
        all_clear = check.call_args.args[-1]
        self.assertNotIn("S", all_clear)
        self.assertNotIn("W", all_clear)
        self.assertIn("A", all_clear)
        self.assertIn("B", all_clear)

    def test_formation_alert_reconciles_with_sh_id_not_wp(self):
        with patch("totalmarker.storm_sources._reconcile_jtwc", wraps=_reconcile_jtwc) as check:
            collect_snapshot(captured(), now=NOW)
        args = list(check.call_args.args)
        args[3] = {"SH972027": FormationAlert(TrackPoint(NOW - 3600, -12.4, 138.0),
                                             "97S", False)}
        self.assertEqual([s.id for s in _reconcile_jtwc(*args)], ["SH972027"])
        args[3] = {"WP972027": FormationAlert(TrackPoint(NOW - 3600, -12.4, 138.0),
                                             "97S", False)}
        with self.assertRaisesRegex(FeedError, "no active advisory invest"):
            _reconcile_jtwc(*args)
        # A residual cancellation cannot be retired by the empty ABIO section
        # while a distinct active S invest is reported elsewhere.
        args[3] = {"SH962027": FormationAlert(TrackPoint(NOW - 23 * 3600, -8.0, 90.0),
                                             "96S", True)}
        with self.assertRaisesRegex(FeedError, "no active advisory invest"):
            _reconcile_jtwc(*args)

    def test_explicit_dissipation_in_either_heading_retires_only_the_invest(self):
        source = captured().payloads[JTWC + "abpwweb.txt"]
        for body in (dissipated_heading(source), corrected_heading(dissipated_heading(source))):
            with self.subTest(corrected=body.index(b"INVEST 97S") > body.index(b"2. SOUTH PACIFIC AREA")):
                advisory = parse_advisory(body, "abpw")
                dissipations = [entry for area in advisory.areas for entry in area.dissipated]
                self.assertEqual([(d.identity, d.code) for d in dissipations],
                                 [("SH972027", "97S")])
                self.assertEqual(advisory.invests, ())
                packet = captured()
                packet.payloads[JTWC + "abpwweb.txt"] = body
                snapshot = collect_snapshot(packet, now=NOW)
                self.assertEqual(snapshot.storms,
                                 tuple(s for s in collect_snapshot(captured(), now=NOW).storms
                                       if s.id == "SH092027"))
        settings = self.config("StormCheckIntervalSeconds=0\n")
        result = run(self.fs, settings, fetcher=captured(), now=NOW)
        self.assertEqual((result.outcome, result.count), ("changed", 2), result.message)
        packet = captured()
        packet.payloads[JTWC + "abpwweb.txt"] = corrected_heading(dissipated_heading(source))
        result = run(self.fs, settings, fetcher=packet, now=NOW + 60)
        self.assertEqual((result.outcome, result.count), ("changed", 1), result.message)
        marker, arc = self.fs.read(settings.storm.marker), self.fs.read(settings.storm.arc)
        self.assertNotIn(b"97S", marker + arc)
        self.assertIn(b'"Nine"', marker)

    def test_dissipation_requires_complete_wording_and_valid_previous_geography(self):
        raw = dissipated_heading(captured().payloads[JTWC + "abpwweb.txt"])
        for body in (raw, corrected_heading(raw)):
            for old, new in (
                (b"12.7S 138.1E", b"12.7N 138.1E"),
                (b"12.7S 138.1E", b"12.7S 100.0E"),
                (b"12.7S 138.1E", b"12.7S 138.1W"),
                (b"12.7S 138.1E", b"0.0S 138.1E"),
                (b"12.7S 138.1E", b"91.0S 138.1E"),
                (b"INVEST 97S", b"INVEST 97A"),
                (b"INVEST 97S", b"INVEST 07S"),
                (b"HAS DISSIPATED AND IS NO LONGER SUSPECT", b"MAY DISSIPATE AND IS NO LONGER SUSPECT"),
                (b"24 HOURS.", b"24 HOURS. ANOTHER FIX WAS REPORTED."),
            ):
                with self.subTest(new=new), self.assertRaises(FeedError):
                    parse_advisory(body.replace(old, new, 1), "abpw")

    def test_dissipation_reconciles_only_matching_cancelled_formation_alert(self):
        packet = captured()
        uri = JTWC + "abpwweb.txt"
        packet.payloads[uri] = corrected_heading(dissipated_heading(packet.payloads[uri]))
        with patch("totalmarker.storm_sources._reconcile_jtwc", wraps=_reconcile_jtwc) as check:
            collect_snapshot(packet, now=NOW)
        args = list(check.call_args.args)
        self.assertNotIn("S", args[-1])
        for cancelled, time, succeeds in (
            (True, NOW - 3600, True),
            (False, NOW - 3600, False),
            (True, NOW + 60, False),
        ):
            args[3] = {"SH972027": FormationAlert(TrackPoint(time, -12.7, 138.1),
                                                 "97S", cancelled)}
            with self.subTest(cancelled=cancelled, time=time):
                if succeeds:
                    self.assertEqual(_reconcile_jtwc(*args), ())
                else:
                    with self.assertRaises(FeedError):
                        _reconcile_jtwc(*args)
        # A specific stand-down is not a regional all-clear for another S.
        args[3] = {"SH962027": FormationAlert(TrackPoint(NOW - 23 * 3600, -8.0, 90.0),
                                             "96S", True)}
        with self.assertRaisesRegex(FeedError, "no active advisory invest"):
            _reconcile_jtwc(*args)

    def test_disputed_stand_down_cannot_hide_an_active_companion(self):
        packet = captured()
        uri = JTWC + "abpwweb.txt"
        packet.payloads[uri] = dissipated_heading(packet.payloads[uri])
        uri = JTWC + "abioweb.txt"
        raw = packet.payloads[uri]
        section = raw.index(b"2. SOUTH INDIAN OCEAN AREA")
        packet.payloads[uri] = raw[:section] + raw[section:].replace(
            b"B. TROPICAL DISTURBANCE SUMMARY: NONE.",
            b"B. TROPICAL DISTURBANCE SUMMARY:\r\n"
            b"      (1) AN AREA OF CONVECTION (INVEST 97S) HAS PERSISTED NEAR "
            b"5.3S 90.0E.\r\n      (2) NO OTHER SUSPECT AREAS.")
        with self.assertRaisesRegex(FeedError, "matches both active and dissipated advisory invests"):
            collect_snapshot(packet, now=NOW)

    def test_repeated_dissipation_in_companion_bulletin_is_ambiguous(self):
        packet = captured()
        uri = JTWC + "abpwweb.txt"
        packet.payloads[uri] = dissipated_heading(packet.payloads[uri])
        uri = JTWC + "abioweb.txt"
        raw = packet.payloads[uri]
        section = raw.index(b"2. SOUTH INDIAN OCEAN AREA")
        packet.payloads[uri] = raw[:section] + raw[section:].replace(
            b"B. TROPICAL DISTURBANCE SUMMARY: NONE.",
            b"B. TROPICAL DISTURBANCE SUMMARY:\r\n"
            b"      (1) THE AREA OF CONVECTION (INVEST 97S) PREVIOUSLY LOCATED NEAR "
            b"5.3S 90.0E HAS DISSIPATED AND IS NO LONGER SUSPECT FOR THE DEVELOPMENT "
            b"OF A SIGNIFICANT TROPICAL CYCLONE IN THE NEXT 24 HOURS.\r\n"
            b"      (2) NO OTHER SUSPECT AREAS.")
        with self.assertRaisesRegex(FeedError, "ambiguous advisory dissipation"):
            collect_snapshot(packet, now=NOW)

    def test_dissipated_and_active_different_suffix_same_id_in_one_bulletin_fails(self):
        raw = (CAPTURE / "abpw-0900.txt").read_bytes()
        start = raw.index(b"      (1) AN AREA OF CONVECTION (INVEST 97S)")
        end = raw.index(b"      (2) NO OTHER SUSPECT AREAS", start)
        stand_down = (
            b"      (1) THE AREA OF CONVECTION (INVEST 97S) PREVIOUSLY LOCATED NEAR "
            b"12.4S 138.0E HAS DISSIPATED AND IS NO LONGER SUSPECT FOR THE DEVELOPMENT "
            b"OF A SIGNIFICANT TROPICAL CYCLONE IN THE NEXT 24 HOURS.\r\n")
        body = raw[:start] + stand_down + raw[end:]
        for candidate in (body, corrected_heading(body)):
            with self.assertRaisesRegex(FeedError, "repeats an invest"):
                parse_advisory(candidate.replace(b"INVEST 99P", b"INVEST 97P"), "abpw")

    def test_conflicting_southern_invest_in_companion_bulletin_still_fails(self):
        packet = captured()
        uri = JTWC + "abioweb.txt"
        raw = packet.payloads[uri]
        section = raw.index(b"2. SOUTH INDIAN OCEAN AREA")
        packet.payloads[uri] = raw[:section] + raw[section:].replace(
            b"B. TROPICAL DISTURBANCE SUMMARY: NONE.",
            b"B. TROPICAL DISTURBANCE SUMMARY:\r\n"
            b"      (1) AN AREA OF CONVECTION (INVEST 97S) HAS PERSISTED NEAR "
            b"5.3S 90.0E.\r\n      (2) NO OTHER SUSPECT AREAS.")
        with self.assertRaisesRegex(FeedError, "identifier is duplicated"):
            collect_snapshot(packet, now=NOW)

    def test_unrelated_wrong_codes_and_coordinates_still_fail(self):
        raw = captured().payloads[JTWC + "abpwweb.txt"]
        for old, new in (
            (b"INVEST 97S", b"INVEST 97P"),
            (b"INVEST 97S", b"INVEST 97A"),
            (b"INVEST 97S", b"INVEST 07S"),
            (b"12.7S 138.1E", b"12.7N 138.1E"),
            (b"12.7S 138.1E", b"12.7S 100.0E"),
            (b"12.7S 138.1E", b"12.7S 138.1W"),
            (b"12.7S 138.1E", b"0.0S 138.1E"),
        ):
            with self.subTest(new=new), self.assertRaisesRegex(FeedError, "basin-valid invest code"):
                parse_advisory(raw.replace(old, new), "abpw")

    def test_ambiguous_and_duplicate_invests_still_fail(self):
        raw = captured().payloads[JTWC + "abpwweb.txt"]
        start = raw.index(b"      (1) THE AREA OF CONVECTION (INVEST 97S)")
        end = raw.index(b"      (2) NO OTHER SUSPECT AREAS", start)
        paragraph = raw[start:end]
        with self.assertRaisesRegex(FeedError, "basin-valid invest code"):
            parse_advisory(raw.replace(b"APPROXIMATELY 79 NM EAST-", b"INVEST 98S APPROXIMATELY 79 NM EAST-"), "abpw")
        with self.assertRaisesRegex(FeedError, "repeats an invest code"):
            parse_advisory(raw[:end] + paragraph.replace(b"(1)", b"(2)", 1)
                           + raw[end:].replace(b"(2) NO OTHER", b"(3) NO OTHER", 1), "abpw")

    def test_different_suffix_same_southern_id_is_not_a_second_storm(self):
        raw = (CAPTURE / "abpw-0900.txt").read_bytes()
        for body in (raw, corrected_heading(raw)):
            with self.assertRaisesRegex(FeedError, "repeats an invest"):
                parse_advisory(body.replace(b"INVEST 99P", b"INVEST 97P"), "abpw")

    def test_missing_numbered_warning_and_stale_advisory_remain_rejected(self):
        packet = captured()
        raw = packet.payloads[JTWC + "abpwweb.txt"]
        packet.payloads[JTWC + "abpwweb.txt"] = raw.replace(b"CYCLONE 09P", b"CYCLONE 08P")
        with self.assertRaises(FeedError):
            collect_snapshot(packet, now=NOW)
        with self.assertRaises(FeedError):
            collect_snapshot(captured(), now=NOW + 13 * 3600)
