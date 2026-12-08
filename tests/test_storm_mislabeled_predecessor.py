"""Replay the December 8 JTWC promotion with public advisories and warnings."""
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from totalmarker.errors import FeedError
from totalmarker.features.storm import run
from totalmarker.storm_advisory import parse_advisory
from totalmarker.storm_sources import collect_snapshot
from .support import Sandbox
from .support_storm import JTWC, ReceiptPacket


CAPTURE = Path(__file__).parent / "fixtures/storm/live-20261208-mislabeled-predecessor"
NOW = datetime(2026, 12, 8, 16, 10, tzinfo=timezone.utc).timestamp()


def history(code, name, stamp, lon, lat):
    # The rejection capture truncates the real KMZ files. The rest of the
    # responses are byte-exact; supply a synthetic, valid KMZ per warning.
    xml = f"""<kml xmlns="http://www.opengis.net/kml/2.2"><Document><Folder>
      <name>{name}</name><description>{code} ({name}) WARNING</description>
      <Folder><name>Previous Best Track Posits</name><Placemark>
      <name>{stamp}</name><Point><coordinates>{lon},{lat},0</coordinates></Point>
      </Placemark></Folder></Folder></Document></kml>"""
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        archive.writestr("doc.kml", xml)
    return output.getvalue()


def captured():
    # The rejection record does not retain response headers. Supply a valid
    # test Date for the captured empty NHC index, not a claimed real header.
    packet = ReceiptPacket(CAPTURE, default_date="Tue, 08 Dec 2026 16:10:00 GMT")
    packet.payloads[JTWC + "io0626.kmz"] = history("06B", "Six", "26120806Z", 80.8, 3.6)
    packet.payloads[JTWC + "sh0527.kmz"] = history("05S", "Bertrand", "26120800Z", 81.8, -6.0)
    return packet


class StormMislabeledPredecessorTests(Sandbox):
    def test_retired_invest_suffix_does_not_hide_current_storms(self):
        packet = captured()
        packet.assert_integrity(self)
        abio = parse_advisory(packet.payloads[JTWC + "abioweb.txt"], "abio")
        self.assertEqual(abio.areas[0].promotions, (("93P", "06B"),))
        self.assertEqual(abio.areas[0].invests, ())
        snapshot = collect_snapshot(packet, now=NOW)
        self.assertEqual({storm.name for storm in snapshot.storms},
                         {"Six", "Bertrand", "Invest 92P"})
        settings = self.config("StormCheckIntervalSeconds=0\n")
        result = run(self.fs, settings, fetcher=captured(), now=NOW)
        self.assertEqual((result.outcome, result.count), ("changed", 3), result.message)
        marker = self.fs.read(settings.storm.marker)
        arc = self.fs.read(settings.storm.arc)
        self.assertIn(b'"Six"', marker)
        self.assertIn(b'"Bertrand"', marker)
        self.assertIn(b'"Invest 92P"', marker)
        self.assertNotIn(b"93P", marker + arc)
        self.assertIn(b"color=", arc)

    def test_only_same_area_numbered_promotion_can_use_retired_foreign_code(self):
        raw = (CAPTURE / "abioweb.txt").read_bytes()
        start = raw.index(b"(1) THE AREA OF CONVECTION")
        end = raw.index(b"(2) NO OTHER SUSPECT AREAS")
        active = (b"(1) AN AREA OF CONVECTION (INVEST 93P) IS NOW LOCATED "
                  b"NEAR 4.4N 83.2E.\r\n      ")
        dissipated = (
            b"(1) THE AREA OF CONVECTION (INVEST 93P) PREVIOUSLY LOCATED NEAR "
            b"4.4N 83.2E HAS DISSIPATED AND IS NO LONGER SUSPECT FOR THE "
            b"DEVELOPMENT OF A SIGNIFICANT TROPICAL CYCLONE IN THE NEXT 24 HOURS.\r\n      ")
        for label, body, message in (
            ("active", raw[:start] + active + raw[end:], "basin-valid invest code"),
            ("dissipated", raw[:start] + dissipated + raw[end:], "basin-valid invest code"),
            ("foreign unknown suffix", raw.replace(b"93P", b"93Z"), "basin-valid invest code"),
            ("foreign not an invest", raw.replace(b"93P", b"03P"), "basin-valid invest code"),
            ("different area", raw.replace(b"SEE PARA. \r\n1.A.", b"SEE PARA. \r\n2.A."),
             "promoted invest reference is ambiguous"),
            ("missing warning paragraph", raw.replace(b"1.A.(1)", b"1.A.(9)"),
             "promoted invest reference is ambiguous"),
        ):
            self.assertNotEqual(body, raw, label)
            with self.subTest(label=label):
                with self.assertRaisesRegex(FeedError, message):
                    parse_advisory(body, "abio")

    def test_conflicting_active_report_preserves_last_good(self):
        settings = self.config("StormCheckIntervalSeconds=0\n")
        initial = run(self.fs, settings, fetcher=captured(), now=NOW)
        self.assertEqual((initial.outcome, initial.count), ("changed", 3), initial.message)
        saved = self.fs.read(settings.storm.marker), self.fs.read(settings.storm.arc)
        packet = captured()
        url = JTWC + "abpwweb.txt"
        raw = packet.payloads[url]
        self.assertIn(b"INVEST 92P", raw)
        packet.payloads[url] = raw.replace(b"92P", b"93P")
        with self.assertRaisesRegex(FeedError, "promoted invest also listed as active or dissipated"):
            collect_snapshot(packet, now=NOW + 60)
        failed = run(self.fs, settings, fetcher=packet, now=NOW + 60)
        self.assertEqual((failed.outcome, failed.successful_at), ("failed", NOW))
        self.assertEqual((self.fs.read(settings.storm.marker), self.fs.read(settings.storm.arc)),
                         saved)

    def test_other_bulletin_cannot_dissipate_or_promote_the_same_predecessor(self):
        url = JTWC + "abpwweb.txt"
        raw = captured().payloads[url]
        north, sep, south = raw.partition(b"\r\n2. SOUTH PACIFIC AREA")
        self.assertTrue(sep)
        start = south.index(b"(1) AN AREA OF CONVECTION")
        end = south.index(b"(2) NO OTHER SUSPECT AREAS")
        retired = (
            b"(1) THE AREA OF CONVECTION (INVEST 93P) PREVIOUSLY LOCATED NEAR "
            b"9.2S 172.3E ")
        dissipated = retired + (
            b"HAS DISSIPATED AND IS NO LONGER SUSPECT FOR THE DEVELOPMENT OF A "
            b"SIGNIFICANT TROPICAL CYCLONE IN THE NEXT 24 HOURS.\r\n      ")
        promoted = retired + (
            b"IS NOW THE SUBJECT OF A TROPICAL CYCLONE WARNING. SEE PARA. "
            b"2.A.(1) FOR FURTHER DETAILS.\r\n      ")
        dup = (south[:start] + promoted + south[end:]).replace(
            b"A. TROPICAL CYCLONE SUMMARY: NONE.",
            b"A. TROPICAL CYCLONE SUMMARY:\r\n      (1) TROPICAL CYCLONE 07P.")
        for modified, message in (
            (south[:start] + dissipated + south[end:], "also listed as active or dissipated"),
            (dup, "advisories repeat a promoted invest code"),
        ):
            packet = captured()
            packet.payloads[url] = north + sep + modified
            with self.subTest(reason=message):
                with self.assertRaisesRegex(FeedError, message):
                    collect_snapshot(packet, now=NOW + 60)
