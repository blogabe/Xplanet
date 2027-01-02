"""A real final warning may leave RSS, but ambiguous absence is degraded."""
from datetime import datetime, timezone
from pathlib import Path

from totalmarker.features.storm import run
from totalmarker.storm_sources import collect_snapshot
from totalmarker.storm_advisory import parse_advisory
from .support import Sandbox
from .support_storm import ReceiptPacket, JTWC

FIXTURE=Path(__file__).parent/"fixtures/storm/live-20261106-final-warning"
AT=datetime(2026,11,6,6,57,tzinfo=timezone.utc).timestamp()


class FinalWarningTests(Sandbox):
    def test_explicit_final_warning_can_be_absent_from_rss(self):
        packet=ReceiptPacket(FIXTURE)
        packet.assert_integrity(self)
        a=parse_advisory(packet.payloads[JTWC+"abpwweb.txt"],"abpw",now=AT)
        self.assertEqual(a.listed,{"WP30"})
        self.assertEqual(a.final,{"WP30"})
        s=collect_snapshot(packet,now=AT)
        self.assertEqual({row.id for row in s.storms},{"WP992026","SH942027"})
        self.assertEqual(s.gaps,())

    def test_ambiguous_final_warning_leaves_invests_visible_and_red(self):
        for substitute in (b"WARNING",b"UNKNOWN WARNING"):
            with self.subTest(substitute=substitute):
                packet=ReceiptPacket(FIXTURE)
                uri=JTWC+"abpwweb.txt"
                packet.payloads[uri]=packet.payloads[uri].replace(b"FINAL WARNING",substitute).replace(b"FINAL \r\nWARNING",substitute)
                result=collect_snapshot(packet,now=AT)
                self.assertEqual({s.id for s in result.storms},{"WP992026","SH942027"})
                self.assertTrue(result.gaps)
                settings=self.config("StormCheckIntervalSeconds=0\n")
                published=run(self.fs,settings,fetcher=packet,now=AT)
                self.assertEqual((published.outcome,published.count),("failed",2))
                self.assertIn(b"color=Red",self.fs.read(settings.labels))
