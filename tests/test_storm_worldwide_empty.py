"""Explicit RSS all-clear does not imply the separate advisory lane is empty."""
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET
from totalmarker.errors import FeedError
from totalmarker.features.storm import run
from totalmarker.storm_sources import collect_snapshot, collect_provider, parse_jtwc_rss, JTWC_RSS
from .support import Sandbox
from .support_storm import ReceiptPacket, JTWC, empty_advisory

FIXTURE=Path(__file__).parent/"fixtures/storm/live-20261113-no-warnings"
AT=datetime(2026,11,13,4,9,tzinfo=timezone.utc).timestamp()


class WorldwideNoWarningTests(Sandbox):
    def test_original_and_repaired_clear_feed_with_independent_invests(self):
        for rejected in (False,True):
            packet=ReceiptPacket(FIXTURE)
            packet.assert_integrity(self,extra_records=(packet.manifest["rejected_response"],))
            if rejected:
                packet.payloads[JTWC_RSS]=(FIXTURE/"rejected-jtwc-rss.xml").read_bytes()
            products,times=parse_jtwc_rss(packet.payloads[JTWC_RSS])
            self.assertEqual(products,())
            self.assertEqual(len(set(times.values())),1)
            s=collect_snapshot(packet,now=AT)
            self.assertEqual({r.id for r in s.storms},{"IO922026","SH952027"})
            self.assertEqual(s.gaps,())
            self.assertEqual(set(packet.calls),set(packet.payloads))

    def test_ambiguous_combined_empty_feed_fails_closed(self):
        original=ReceiptPacket(FIXTURE).payloads[JTWC_RSS]
        for changed in (original.replace(b"There are no active tropical warnings",b"Unknown warning status"),
                        original.replace(b", or Southern Hemisphere at this time.",b" at this time."),
                        original.replace(b"at this time.",b"at this time. Except a current warning."),
                        original[:len(original)//2]):
            with self.subTest(changed=changed[:80]),self.assertRaises(FeedError):
                parse_jtwc_rss(changed)
        for field in ("pubDate","description"):
            root=ET.fromstring(original)
            item=root.find("./channel/item")
            item.remove(item.find(field))
            with self.assertRaises(FeedError):
                parse_jtwc_rss(ET.tostring(root))

    def test_missing_advisory_links_do_not_change_warning_coverage(self):
        source=ReceiptPacket(FIXTURE)
        original=source.payloads[JTWC_RSS]
        self.assertEqual(parse_jtwc_rss(original.replace(b"abioweb.txt",b"broken.txt")),parse_jtwc_rss(original))

    def test_combined_timestamp_enforces_freshness(self):
        for stamp in ("Thu, 12 Nov 26 03:00:00 +0000","Sat, 14 Nov 26 04:00:00 +0000","invalid"):
            packet=ReceiptPacket(FIXTURE)
            root=ET.fromstring(packet.payloads[JTWC_RSS])
            root.find("./channel/item/pubDate").text=stamp
            packet.payloads[JTWC_RSS]=ET.tostring(root)
            with self.subTest(stamp=stamp),self.assertRaises(FeedError):
                collect_provider("jtwc",packet,now=AT)

    def test_bulletin_only_cyclone_is_flagged_not_invented(self):
        packet=ReceiptPacket(FIXTURE)
        uri=JTWC+"abioweb.txt"
        packet.payloads[uri]=packet.payloads[uri].replace(b"TROPICAL CYCLONE SUMMARY: NONE.",
            b"TROPICAL CYCLONE SUMMARY:\r\n(1) TROPICAL CYCLONE 01B.",1)
        s=collect_snapshot(packet,now=AT)
        self.assertTrue(s.gaps)
        self.assertEqual({r.id for r in s.storms},{"IO922026","SH952027"})
        settings=self.config("StormCheckIntervalSeconds=0\n")
        p=run(self.fs,settings,fetcher=packet,now=AT)
        self.assertEqual((p.outcome,p.count),("failed",2))
        self.assertIn(b"color=Red",self.fs.read(settings.labels))

    def test_all_three_explicit_clear_lanes_allow_truly_empty_success(self):
        packet=ReceiptPacket(FIXTURE)
        for kind in ("abio","abpw"):
            packet.payloads[JTWC+kind+"web.txt"]=empty_advisory(kind).replace(
                b"190900",b"130000").replace(b"200600",b"140000").replace(b"OCT2026",b"NOV2026")
        s=collect_snapshot(packet,now=AT)
        self.assertEqual(s.storms,())
        self.assertEqual(s.gaps,())
        settings=self.config("StormCheckIntervalSeconds=0\n")
        p=run(self.fs,settings,fetcher=packet,now=AT)
        self.assertEqual((p.outcome,p.count,p.successful_at),("changed",0,AT))

    def test_unrelated_no_active_text_is_not_an_explicit_regional_clear(self):
        from .support_storm import empty_rss
        with self.assertRaises(FeedError):
            parse_jtwc_rss(empty_rss().replace(b"No active tropical systems",b"No active alerts; warning status unknown"))
