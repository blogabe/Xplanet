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
        result = collect_snapshot(packet, now=NOW)
        self.assertEqual({s.id for s in result.storms}, {"IO062026","SH052027","SH922027"})
        self.assertEqual(result.gaps, ())
        self.assertTrue(all(s.forecast for s in result.storms if s.name != "Invest 92P"))
