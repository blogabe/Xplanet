"""The captured southern-invest incident must not interrupt numbered warnings."""
from datetime import datetime, timezone
from pathlib import Path

from totalmarker.features.storm import run
from totalmarker.storm_sources import collect_provider, JTWC_RSS
from .support import Sandbox
from .support_storm import JTWC, ReceiptPacket

CAPTURE = Path(__file__).parent / "fixtures/storm/live-20270102-misfiled-invest"
NOW = datetime(2027, 1, 2, 15, 10, tzinfo=timezone.utc).timestamp()


def packet():
    return ReceiptPacket(CAPTURE, default_date="Sat, 02 Jan 2027 15:10:05 GMT")


def overlapping_bulletin():
    from .test_storm_misfiled_southern_invest import corrected_heading
    raw = corrected_heading(packet().payloads[JTWC + "abpwweb.txt"]).replace(b"INVEST 97S", b"INVEST 09P")
    return raw.replace(b"(3) NO OTHER SUSPECT AREAS.",
                       b"(3) THE AREA OF CONVECTION (INVEST 98P) LOCATED NEAR 11.0S 159.0E.\r\n"
                       b"      (4) NO OTHER SUSPECT AREAS.", 1)


class IndependentLaneTests(Sandbox):
    def test_cyclones_require_no_advisory_or_formation_alert_body(self):
        source = packet()
        source.assert_integrity(self)
        source.payloads.pop(JTWC + "abpwweb.txt")
        source.payloads.pop(JTWC + "abioweb.txt")
        snapshot = collect_provider("jtwc", source, now=NOW)
        self.assertEqual([s.id for s in snapshot.storms], ["SH092027"])
        self.assertTrue(snapshot.storms[0].history)
        self.assertTrue(snapshot.storms[0].forecast)
        self.assertNotIn(JTWC + "abpwweb.txt", source.calls)
        self.assertNotIn(JTWC + "abioweb.txt", source.calls)

    def test_invests_require_no_index_or_warning_body(self):
        source = packet()
        source.payloads.pop(JTWC_RSS)
        source.payloads.pop(JTWC + "sh0927web.txt")
        source.payloads.pop(JTWC + "sh0927.kmz")
        snapshot = collect_provider("invests", source, now=NOW)
        self.assertEqual([s.id for s in snapshot.storms], ["SH972027"])
        self.assertEqual((snapshot.storms[0].history, snapshot.storms[0].forecast), ((), ()))
        self.assertEqual(set(source.calls), {JTWC + "abpwweb.txt", JTWC + "abioweb.txt"})

    def test_cold_install_damaged_invest_publishes_verified_cyclone(self):
        source = packet()
        uri = JTWC + "abpwweb.txt"
        source.payloads[uri] = source.payloads[uri].replace(b"IS NOW LOCATED NEAR", b"UNRECOGNIZED POSITION")
        settings = self.config("StormCheckIntervalSeconds=0\n")
        result = run(self.fs, settings, fetcher=source, now=NOW)
        self.assertEqual(result.outcome, "failed", result.message)
        self.assertEqual(result.count, 1)
        self.assertIsNone(result.successful_at)
        self.assertIn(b"Nine", self.fs.read(settings.storm.marker))
        self.assertNotIn(b"Invest 97S", self.fs.read(settings.storm.marker))
        self.assertIn(b"color=Red", self.fs.read(settings.labels))

    def test_cold_install_bad_index_retains_independent_invest(self):
        source = packet()
        source.payloads[JTWC_RSS] = b"broken RSS"
        settings = self.config("StormCheckIntervalSeconds=0\n")
        result = run(self.fs, settings, fetcher=source, now=NOW)
        self.assertEqual(result.outcome, "failed", result.message)
        self.assertEqual(result.count, 1)
        self.assertIn(b"Invest 97S", self.fs.read(settings.storm.marker))
        self.assertNotIn(b"Nine", self.fs.read(settings.storm.marker))
        self.assertIsNone(result.successful_at)
        self.assertIn(b"color=Red", self.fs.read(settings.labels))

    def test_numbered_invest_is_not_a_second_warning(self):
        # The old parser accepts the real Dec 20 INVEST 07P. Simulate that
        # designation colliding with 09P from the actual Jan 2 warning packet.
        source = packet()
        uri = JTWC + "abpwweb.txt"
        source.payloads[uri] = overlapping_bulletin()
        settings = self.config("StormCheckIntervalSeconds=0\n")
        result = run(self.fs, settings, fetcher=source, now=NOW)
        self.assertEqual((result.outcome, result.count), ("failed", 2), result.message)
        self.assertIn("numbered warning takes precedence", result.message)
        self.assertIn(b"Nine", self.fs.read(settings.storm.marker))
        self.assertNotIn(b"Invest 09P", self.fs.read(settings.storm.marker))
        self.assertIn(b"Invest 98P", self.fs.read(settings.storm.marker))
        self.assertTrue(self.read_state(settings)["products"]["storm"]["invest_failure"])

    def test_retained_numbered_invest_cannot_duplicate_new_warning(self):
        from .support_storm import empty_rss
        source = packet()
        uri = JTWC + "abpwweb.txt"
        source.payloads[uri] = overlapping_bulletin()
        source.payloads[JTWC_RSS] = empty_rss().replace(
            b"Mon, 19 Oct 26 09:00:00 GMT", b"Sat, 02 Jan 27 15:10:00 GMT").replace(
            b"Mon, 19 Oct 26 09:00:00 +0000", b"Sat, 02 Jan 27 15:10:00 +0000")
        settings = self.config("StormCheckIntervalSeconds=0\n")
        old = run(self.fs, settings, fetcher=source, now=NOW)
        self.assertEqual(old.count, 2, old.message)
        self.assertIn(b"Invest 09P", self.fs.read(settings.storm.marker))
        self.assertIn(b"Invest 98P", self.fs.read(settings.storm.marker))
        later = packet()
        later.payloads[uri] = b"unreadable bulletin"
        result = run(self.fs, settings, fetcher=later, now=NOW + 60)
        self.assertEqual((result.outcome, result.count), ("failed", 1), result.message)
        self.assertIn("ABPW advisory lacks one dated header", result.message)
        self.assertIn("numbered warning takes precedence over invest", result.message)
        self.assertIn(b"Nine", self.fs.read(settings.storm.marker))
        self.assertNotIn(b"Invest 09P", self.fs.read(settings.storm.marker))
        self.assertNotIn(b"Invest 98P", self.fs.read(settings.storm.marker))

    def test_fresh_invests_do_not_duplicate_retained_warning(self):
        settings = self.config("StormCheckIntervalSeconds=0\n")
        first = run(self.fs, settings, fetcher=packet(), now=NOW)
        self.assertEqual((first.outcome, first.count), ("changed", 2))
        source = packet()
        source.payloads[JTWC_RSS] = b"unreadable index"
        source.payloads[JTWC + "abpwweb.txt"] = overlapping_bulletin()
        result = run(self.fs, settings, fetcher=source, now=NOW+60)
        self.assertEqual((result.outcome, result.count), ("failed", 2), result.message)
        marker = self.fs.read(settings.storm.marker)
        self.assertIn(b"Nine", marker)
        self.assertIn(b"Invest 98P", marker)
        self.assertNotIn(b"Invest 09P", marker)
        self.assertNotIn(b"Invest 97S", marker)
        self.assertEqual(result.successful_at, NOW)

    def test_upgrade_unknown_ids_retains_flagged_legacy_block_without_duplicates(self):
        import json
        settings = self.config("StormCheckIntervalSeconds=0\n")
        first = run(self.fs, settings, fetcher=packet(), now=NOW)
        self.assertEqual(first.count, 2)
        # Emulate exactly the older layout: separate invest facts coalesced
        # into the old JTWC fact, with no identity list. No data is guessed.
        state = self.read_state(settings)
        old = state["products"]["storm"]
        for key in ("marker_bytes", "arc_bytes", "count"):
            old["providers"]["jtwc"][key] += old["invests"][key]
        for key in ("source_at", "valid_until_at"):
            old["providers"]["jtwc"][key] = min(old["providers"]["jtwc"][key], old["invests"][key])
        for key in ("invests", "lane_ids", "lane_layout", "combined_jtwc"):
            old.pop(key, None)
        old["source_key"] = "a"*64
        self.fs.write(settings.state, json.dumps(state).encode())
        broken = packet()
        broken.payloads[JTWC_RSS] = b"bad RSS"
        broken.payloads[JTWC + "abpwweb.txt"] = overlapping_bulletin()
        result = run(self.fs, settings, fetcher=broken, now=NOW+60)
        self.assertEqual((result.outcome, result.count), ("failed", 2), result.message)
        self.assertIn("legacy combined JTWC", result.message)
        marker = self.fs.read(settings.storm.marker)
        self.assertIn(b"Nine", marker)
        self.assertIn(b"Invest 97S", marker)
        self.assertNotIn(b"Invest 09P", marker)
        self.assertNotIn(b"Invest 98P", marker)
        self.assertIn(b"color=Red", self.fs.read(settings.labels))
        # The next successful warning replaces the old combined block; an
        # unreadable advisory cannot make unverifiable legacy invests reappear.
        recovery = packet()
        recovery.payloads[JTWC + "abpwweb.txt"] = b"broken"
        result = run(self.fs, settings, fetcher=recovery, now=NOW+120)
        self.assertEqual((result.outcome, result.count), ("failed", 1))
        self.assertIn(b"Nine", self.fs.read(settings.storm.marker))
        self.assertNotIn(b"Invest 97S", self.fs.read(settings.storm.marker))

    def test_reupgrade_ignores_stale_split_metadata_after_old_publisher(self):
        import json
        settings = self.config("StormCheckIntervalSeconds=0\n")
        first = run(self.fs, settings, fetcher=packet(), now=NOW)
        self.assertEqual((first.outcome, first.count), ("changed", 2))
        state = self.read_state(settings)
        record = state["products"]["storm"]
        original_layout = record["lane_layout"]
        original_ids = record["lane_ids"]
        # Match the old publisher: it saves combined JTWC byte/count facts
        # and its own source key, while preserving unknown additive fields.
        # The captured packet has identical combined marker/arc bytes.
        for key in ("marker_bytes", "arc_bytes", "count"):
            record["providers"]["jtwc"][key] += record["invests"][key]
        for key in ("source_at", "valid_until_at"):
            record["providers"]["jtwc"][key] = min(
                record["providers"]["jtwc"][key], record["invests"][key])
        record["source_key"] = "b" * 64
        record["checked_at"] = record["fetched_at"] = record["successful_at"] = NOW + 30
        self.assertEqual(record["lane_layout"], original_layout)
        self.assertEqual(record["lane_ids"], original_ids)
        self.assertIn("invests", record)
        self.fs.write(settings.state, json.dumps(state).encode())
        broken = packet()
        broken.payloads[JTWC_RSS] = b"bad RSS"
        broken.payloads[JTWC + "abpwweb.txt"] = overlapping_bulletin()
        result = run(self.fs, settings, fetcher=broken, now=NOW + 60)
        self.assertEqual((result.outcome, result.count), ("failed", 2), result.message)
        self.assertIn("legacy combined JTWC", result.message)
        marker = self.fs.read(settings.storm.marker)
        self.assertIn(b"Nine", marker)
        self.assertIn(b"Invest 97S", marker)
        self.assertNotIn(b"Invest 09P", marker)
        self.assertNotIn(b"Invest 98P", marker)
        self.assertIn(b"color=Red", self.fs.read(settings.labels))
        final = self.read_state(settings)["products"]["storm"]
        self.assertTrue(final["combined_jtwc"])
        self.assertNotIn("invests", final)

    def test_held_rows_expire_at_most_six_hours_after_own_cutoff(self):
        from dataclasses import replace
        from unittest.mock import patch
        from totalmarker.errors import FeedError
        from totalmarker.storm_sources import collect_snapshot
        baseline = collect_snapshot(packet(), now=NOW)
        snapshots = dict(baseline.providers)
        settings = self.config("StormCheckIntervalSeconds=0\n")
        # An exaggerated label warning must not lengthen the six-hour grace.
        settings = replace(settings, storm=replace(settings.storm, warning=86400))
        with patch("totalmarker.features.storm.collect_provider",
                   side_effect=lambda lane, *a, **kw: snapshots[lane]):
            first = run(self.fs, settings, now=NOW)
        self.assertEqual(first.count, 2)
        cutoff = snapshots["invests"].valid_until_at
        def fail_invests(lane,*args,**kwargs):
            if lane=="invests":
                raise FeedError("stale bulletin")
            # Synthetic independently valid continuing observations; this
            # tests retention, not the live source's clock.
            return replace(snapshots[lane], valid_until_at=kwargs["now"]+3600)
        with patch("totalmarker.features.storm.collect_provider",side_effect=fail_invests):
            at = run(self.fs, settings, now=cutoff+6*3600)
            self.assertEqual((at.count,at.successful_at),(2,NOW))
            after = run(self.fs, settings, now=cutoff+6*3600+1)
        self.assertEqual((after.count,after.successful_at),(1,NOW))
        self.assertIn(b"Nine",self.fs.read(settings.storm.marker))
        self.assertNotIn(b"Invest 97S",self.fs.read(settings.storm.marker))
        self.assertIn(b"color=Red",self.fs.read(settings.labels))

    def test_partial_zero_invests_is_red_even_on_cache_hit_window(self):
        from totalmarker.health import observational_freshness
        source=packet()
        uri=JTWC+"abpwweb.txt"
        source.payloads[uri]=source.payloads[uri].replace(b"IS NOW LOCATED NEAR",b"UNKNOWN POSITION")
        settings=self.config("StormCheckIntervalSeconds=86400\n")
        first=run(self.fs,settings,fetcher=source,now=NOW)
        self.assertEqual((first.outcome,first.count,first.successful_at),("failed",1,None))
        state=self.read_state(settings)["products"]["storm"]
        self.assertEqual(state["invests"]["count"],0)
        self.assertTrue(state["invest_failure"])
        self.assertEqual(observational_freshness("storm",state,NOW),"unknown")
        self.assertIn(b"color=Red",self.fs.read(settings.labels))
        self.assertIn(b"Storm Information Last Updated UNKNOWN",self.fs.read(settings.labels))
        retry=packet()
        passed=run(self.fs,settings,fetcher=retry,now=NOW+60)
        self.assertTrue(retry.calls)
        self.assertEqual((passed.outcome,passed.count,passed.successful_at),("changed",2,NOW+60))
