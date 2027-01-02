"""Run the approved damaged-source matrix against real warning and KMZ bytes."""
from datetime import datetime, timezone
from totalmarker.errors import FeedError
from totalmarker.storm_sources import collect_provider, cyclone_gaps, JTWC_RSS
from .support import Sandbox
from .support_storm import FIXTURES, JTWC, ReceiptPacket, empty_rss
from .test_storm_independent_lanes import packet, NOW
from .test_storm_misfiled_southern_invest import dissipated_heading


class DamageMatrix(Sandbox):
    def test_twelve_bulletin_mutations_cannot_change_verified_numbered_cyclone(self):
        uri=JTWC+"abpwweb.txt"
        raw=packet().payloads[uri]
        warning=collect_provider("jtwc",packet(),now=NOW)
        self.assertTrue(warning.storms[0].history)
        self.assertTrue(warning.storms[0].forecast)
        start=raw.index(b"      (1) THE AREA OF CONVECTION (INVEST 97S)")
        stop=raw.index(b"      (2) NO OTHER SUSPECT AREAS",start)
        # Explicit wrong-area promotion: the numbered warning stays independent.
        promoted=(raw[:start]+b"      (1) THE AREA OF CONVECTION (INVEST 97S) PREVIOUSLY LOCATED NEAR "
                  b"12.7S 138.1E IS NOW THE SUBJECT OF A TROPICAL CYCLONE WARNING. SEE PARA. "
                  b"2.A.(1) FOR FURTHER DETAILS.\r\n"+raw[stop:])
        # Same SH identity in another geographic section.
        southern=raw.index(b"2. SOUTH PACIFIC AREA")
        terminal=raw.index(b"      (2) NO OTHER SUSPECT AREAS",southern)
        duplicate=(raw[:terminal]+b"      (2) THE AREA OF CONVECTION (INVEST 97P) LOCATED NEAR "
                   b"12.7S 138.1E.\r\n"+raw[terminal:].replace(b"(2) NO OTHER",b"(3) NO OTHER",1))
        cases=(
            ("unknown invest",raw.replace(b"IS NOW LOCATED NEAR",b"UNKNOWN POSITION"),0,True),
            ("non-ascii prose",raw.replace(b"10-15KTS","10–15KTS".encode()),1,False),
            ("header missing",raw.split(b"\n",1)[1],None,None),
            ("declared end unreadable",raw.replace(b"030600ZJAN2027//",b"unreadable expiry//"),1,False),
            ("month old",raw.replace(b"030600ZJAN2027//",b"030600ZDEC2026//"),None,None),
            ("heading changed",raw.replace(b"2. SOUTH PACIFIC AREA",b"2. UNKNOWN AREA"),None,None),
            ("section C populated",raw.replace(b"SUBTROPICAL SYSTEM SUMMARY: NONE.",b"SUBTROPICAL SYSTEM SUMMARY: UNSUPPORTED.",1),1,True),
            ("empty body",b"",None,None),("HTML error",b"<html>error</html>",None,None),
            ("both headings same identity",duplicate,0,True),
            ("stand down wrong heading",dissipated_heading(raw),0,False),
            ("promotion wrong heading",promoted,0,True),
        )
        for label,body,count,degraded in cases:
            with self.subTest(case=label):
                source=packet()
                source.payloads[uri]=body
                self.assertNotEqual(body,raw)
                self.assertEqual(collect_provider("jtwc",source,now=NOW),warning)
                self.assertNotIn(uri,source.calls)
                if count is None:
                    with self.assertRaises(FeedError):
                        collect_provider("invests",source,now=NOW)
                else:
                    invests=collect_provider("invests",source,now=NOW)
                    self.assertEqual(len(invests.storms),count)
                    self.assertEqual(bool(invests.gaps),degraded)

    def test_rss_damage_does_not_change_verified_invests(self):
        original=packet()
        expected=collect_provider("invests",original,now=NOW)
        source=packet()
        source.payloads[JTWC_RSS]=source.payloads[JTWC_RSS].replace(
            b"sh0927web.txt",b"unknown.txt")
        with self.assertRaises(FeedError):
            collect_provider("jtwc",source,now=NOW)
        self.assertEqual(collect_provider("invests",source,now=NOW),expected)
        source=packet()
        source.payloads[JTWC_RSS]=source.payloads[JTWC_RSS].replace(
            b"abioweb.txt",b"unknown.txt").replace(b"abpwweb.txt",b"unknown2.txt")
        self.assertEqual(collect_provider("jtwc",source,now=NOW).storms[0].id,"SH092027")
        self.assertEqual(collect_provider("invests",source,now=NOW),expected)
        source=packet()
        source.payloads[JTWC_RSS]=b"not XML"
        with self.assertRaises(FeedError):
            collect_provider("jtwc",source,now=NOW)
        self.assertEqual(collect_provider("invests",source,now=NOW),expected)

    def test_bulletin_only_numbered_warning_is_a_gap_with_invests_intact(self):
        source=packet()
        source.payloads[JTWC_RSS]=empty_rss().replace(
            b"Mon, 19 Oct 26 09:00:00 +0000",b"Sat, 02 Jan 27 15:10:00 +0000")
        warnings=collect_provider("jtwc",source,now=NOW)
        invests=collect_provider("invests",source,now=NOW)
        self.assertEqual(warnings.storms,())
        self.assertEqual([s.id for s in invests.storms],["SH972027"])
        self.assertIn(("SH09","listed in bulletin but not warning feed",""),cyclone_gaps(warnings,invests))

    def test_renamed_numbered_link_beside_known_alert_and_unreadable_alert(self):
        at=datetime(2026,11,18,4,0,tzinfo=timezone.utc).timestamp()
        source=ReceiptPacket(FIXTURES/"live-20261118-tcfa")
        warning=collect_provider("jtwc",source,now=at)
        invests=collect_provider("invests",source,now=at)
        source.payloads[JTWC_RSS]=source.payloads[JTWC_RSS].replace(b"sh0427web.txt",b"renamed.txt")
        with self.assertRaises(FeedError):
            collect_provider("jtwc",source,now=at)
        self.assertEqual(collect_provider("invests",source,now=at),invests)
        source=ReceiptPacket(FIXTURES/"live-20261118-tcfa")
        source.payloads[JTWC+"sh9627web.txt"]=b"unreadable alert body"
        self.assertEqual(collect_provider("jtwc",source,now=at),warning)
        self.assertEqual(collect_provider("invests",source,now=at),invests)
