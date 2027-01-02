"""Known TCFA links remain valid coverage, never body/track dependencies."""
from datetime import datetime, timezone
from pathlib import Path
from totalmarker.errors import FeedError
from totalmarker.storm_sources import collect_snapshot, collect_provider, parse_jtwc_rss, JTWC_RSS
from .support import Sandbox
from .support_storm import ReceiptPacket, JTWC, FIXTURES

CAPTURE=FIXTURES/"live-20261118-tcfa"
NOW=datetime(2026,11,18,4,0,tzinfo=timezone.utc).timestamp()


class FormationAlertTests(Sandbox):
    def test_real_trackless_alert_is_not_requested_and_cyclones_keep_real_tracks(self):
        packet=ReceiptPacket(CAPTURE)
        packet.assert_integrity(self)
        products,_=parse_jtwc_rss(packet.payloads[JTWC_RSS])
        alert=next(p for p in products if p.kind=="formation_alert")
        self.assertEqual(alert.identity,"SH962027")
        self.assertIsNone(alert.kmz_url)
        packet.payloads.pop(alert.warning_url)
        snapshot=collect_snapshot(packet,now=NOW)
        self.assertEqual({s.id for s in snapshot.storms},{"IO052026","SH042027","SH962027"})
        self.assertEqual(snapshot.gaps,())
        self.assertNotIn(alert.warning_url,packet.calls)
        self.assertTrue(all(s.history and s.forecast for s in snapshot.storms if s.id!=alert.identity))

    def test_unfamiliar_warning_link_and_missing_track_are_failed_not_empty(self):
        for old,new in ((b"io0526web.txt",b"renamed.txt"),(b"sh0427web.txt",b"renamedweb.txt"),
                        (b"io0526.kmz",b"wrong.kmz"),(b"sh0427web.txt",b"sh9427web.txt"),
                        (b"TCFA Text",b"Unknown Text")):
            packet=ReceiptPacket(CAPTURE)
            packet.payloads[JTWC_RSS]=packet.payloads[JTWC_RSS].replace(old,new,1)
            with self.subTest(new=new),self.assertRaises(FeedError):
                collect_provider("jtwc",packet,now=NOW)
            result=collect_provider("invests",packet,now=NOW)
            self.assertEqual([s.id for s in result.storms],["SH962027"])

    def test_corrected_cancelled_or_reissued_alert_bytes_never_fetched(self):
        for name,at,url in (
            ("live-20261206-corrected-tcfa",datetime(2026,12,6,8,18,tzinfo=timezone.utc).timestamp(),JTWC+"wp9226web.txt"),
            ("live-20261124-tcfa-reissued",datetime(2026,11,24,4,10,19,tzinfo=timezone.utc).timestamp(),JTWC+"sh9827web.txt"),
            ("live-20261124-early-reissue",datetime(2026,11,24,1,10,5,tzinfo=timezone.utc).timestamp(),JTWC+"sh9827web.txt"),
        ):
            with self.subTest(name=name):
                packet=ReceiptPacket(FIXTURES/name)
                packet.assert_integrity(self)
                packet.payloads[url]=b"deliberately unreadable alert"
                collect_provider("jtwc",packet,now=at)
                self.assertNotIn(url,packet.calls)

    def test_known_numbered_alert_link_can_exist_without_warning_body(self):
        # Synthetic reuse of an explicit TCFA label for a sub-90 identity.
        # 07P is a documented invest designation in the Dec 20 bulletin.
        packet=ReceiptPacket(FIXTURES/"live-20261124-tcfa-reissued")
        packet.payloads[JTWC_RSS]=packet.payloads[JTWC_RSS].replace(b"sh9827",b"sh0727")
        result=collect_provider("jtwc",packet,now=datetime(2026,11,24,4,10,19,tzinfo=timezone.utc).timestamp())
        self.assertEqual(result.storms,())
        self.assertEqual(packet.calls,[JTWC_RSS])
