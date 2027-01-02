"""Offline official NHC/JTWC storm-source and coherent publication checks."""
from dataclasses import replace
from datetime import datetime, timezone
import gzip
import hashlib
from io import BytesIO
import json
import zlib
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

from totalmarker.errors import FeedError, StorageError
from totalmarker.features.clouds import run as run_clouds
from totalmarker.features.storm import (run, _SourceCapture, REJECT_CAPTURE,
                                        CAPTURE_BODY_LIMIT, CAPTURE_TOTAL_LIMIT)
from totalmarker.http import Response
from totalmarker.labels import legacy_time
from totalmarker.state import StormPublisher, load_state, recover_pending
from totalmarker.storm_sources import (collect_provider, collect_snapshot, NHC_ATCF, NHC_INDEX,
                                       JTWC_RSS, parse_jtwc_rss,
                                       parse_jtwc_warning, parse_jtwc_kmz, parse_nhc_best,
                                       _jtwc_url,
                                       parse_nhc_forecast)
from totalmarker.storm_model import render_bodies, StormStyle
from .support import Sandbox

from .support_storm import (FIXTURES, NOW, LIVE_NOW, JTWC, LIVE_ABIO,
                            MappedFetcher, empty_rss, empty_advisory)


class StormSourcesTests(Sandbox):
    def test_cache_revalidates_when_saved_source_coverage_expires(self):
        settings = self.config("StormCheckIntervalSeconds=86400\n")
        first = run(self.fs, settings, fetcher=MappedFetcher(), now=NOW)
        self.assertEqual(first.outcome, "changed")
        record = self.read_state(settings)["products"]["storm"]
        deadline = record["source_valid_until_at"]
        self.assertLess(deadline, NOW + settings.storm.interval)
        marker = self.fs.read(settings.storm.marker)
        arc = self.fs.read(settings.storm.arc)
        cached_fetcher = MappedFetcher()
        cached = run(self.fs, settings, fetcher=cached_fetcher, now=NOW + 60)
        self.assertEqual(cached.outcome, "unchanged")
        self.assertEqual(cached_fetcher.calls, [])
        expired_fetcher = MappedFetcher()
        expired = run(self.fs, settings, fetcher=expired_fetcher, now=deadline + 1)
        self.assertEqual(expired.outcome, "failed")
        self.assertTrue(expired_fetcher.calls)
        self.assertEqual(expired.successful_at, NOW + 60)
        self.assertEqual((self.fs.read(settings.storm.marker),
                          self.fs.read(settings.storm.arc)), (marker, arc))

    def test_only_failed_agency_retains_then_withdraws_its_own_tracks(self):
        settings = self.config("StormCheckIntervalSeconds=0\n")
        first = run(self.fs, settings, fetcher=MappedFetcher(), now=NOW)
        self.assertEqual((first.outcome, first.count), ("changed", 5))
        record = self.read_state(settings)["products"]["storm"]
        cutoff = record["providers"]["jtwc"]["valid_until_at"]
        mixed = MappedFetcher()
        mixed.payloads[JTWC_RSS] = b"invalid RSS"
        mixed.payloads[NHC_INDEX] = mixed.payloads[NHC_INDEX].replace(b"Trudy", b"Trudy Updated")
        error = run(self.fs, settings, fetcher=mixed, now=NOW + 60)
        self.assertEqual((error.outcome, error.count, error.successful_at), ("failed", 5, NOW))
        self.assertIn("JTWC:", error.message)
        self.assertIn("Trudy Updated", self.fs.read(settings.storm.marker).decode())
        self.assertIn("Invest 93S", self.fs.read(settings.storm.marker).decode())
        self.assertIn(b"color=Red", self.fs.read(settings.labels))
        self.assertEqual(self.read_state(settings)["products"]["storm"]["providers"]["jtwc"]
                         ["valid_until_at"], cutoff)

        expired = run(self.fs, settings, fetcher=mixed,
                      now=cutoff + 2 * settings.storm.warning + 1)
        self.assertEqual((expired.outcome, expired.count, expired.successful_at),
                         ("failed", 1, NOW))
        marker = self.fs.read(settings.storm.marker).decode()
        self.assertIn("Trudy Updated", marker)
        self.assertNotIn("Invest 93S", marker)
        self.assertNotIn("Champi", marker)
        record = self.read_state(settings)["products"]["storm"]
        self.assertEqual(list(record["providers"]), ["nhc"])
        self.assertEqual(record["provider_failures"], ["jtwc"])
        self.assertIn(b"color=Red", self.fs.read(settings.labels))

    def test_failed_refresh_with_new_style_retires_expired_verified_agency_parts(self):
        settings = self.config("StormCheckIntervalSeconds=0\n")
        self.assertEqual(run(self.fs, settings, fetcher=MappedFetcher(), now=NOW).count, 5)
        original = self.read_state(settings)["products"]["storm"]
        cutoff = original["providers"]["jtwc"]["valid_until_at"]
        self.assertLess(cutoff, original["providers"]["nhc"]["valid_until_at"])
        new_settings = replace(settings, storm=replace(settings.storm, name_color="Red"))
        failing = MappedFetcher()
        failing.payloads[JTWC_RSS] = b"invalid RSS"
        until = cutoff + min(2*settings.storm.warning, 6*3600)
        at_boundary = run(self.fs, new_settings, fetcher=failing, now=until)
        self.assertEqual(at_boundary.outcome, "failed")
        marker = self.fs.read(settings.storm.marker)
        self.assertIn(b'"Trudy" align=Above color=Red', marker)
        self.assertIn(b'"Champi" align=Above color=SkyBlue', marker)
        self.assertEqual(at_boundary.successful_at, NOW)
        expired = run(self.fs, new_settings, fetcher=failing, now=until + 1)
        self.assertEqual((expired.outcome, expired.count, expired.successful_at),
                         ("failed", 1, NOW))
        marker = self.fs.read(settings.storm.marker)
        self.assertIn(b'"Trudy" align=Above color=Red', marker)
        self.assertNotIn(b"Invest 93S", marker)
        self.assertNotIn(b"Champi", marker)
        record = self.read_state(settings)["products"]["storm"]
        self.assertNotEqual(record["source_key"], original["source_key"])
        self.assertEqual(list(record["providers"]), ["nhc"])
        self.assertEqual(record["provider_failures"], ["jtwc"])
        self.assertTrue(record["invest_failure"])
        self.assertIn(b"color=Red", self.fs.read(settings.labels))

    def test_official_global_fixture_observations_history_and_forecasts(self):
        fetcher = MappedFetcher()
        snapshot = collect_snapshot(fetcher, now=NOW)
        self.assertEqual([storm.id for storm in snapshot.storms],
                         ["EP212026", "WP292026", "SH012027", "IO962026", "SH932027"])
        self.assertEqual(len(fetcher.calls), 10)
        nhc, west, south, io_invest, sh_invest = snapshot.storms
        self.assertEqual((nhc.current.lat, nhc.current.lon), (19.7, -107.6))
        self.assertEqual((west.current.lat, west.current.lon), (14.3, 138.4))
        self.assertEqual((south.current.lat, south.current.lon), (-18.6, -160.2))
        self.assertGreater(len(nhc.history), 20)
        self.assertGreater(len(west.history), 20)
        self.assertGreater(len(south.history), 10)
        self.assertEqual((nhc.forecast[0].lead_hours, west.forecast[0].lead_hours,
                          south.forecast[0].lead_hours), (3, 12, 12))
        self.assertEqual(south.current.at, datetime(2026, 10, 18, 18,
                                                     tzinfo=timezone.utc).timestamp())
        self.assertEqual((io_invest.current.lat, io_invest.current.lon), (4.0, 57.0))
        self.assertEqual((sh_invest.current.lat, sh_invest.current.lon), (3.2, 57.1))
        self.assertEqual([item.name for item in (io_invest, sh_invest)],
                         ["Invest 96A", "Invest 93S"])
        self.assertTrue(all(not item.history and not item.forecast and
                            item.forecast_status == "not_issued"
                            for item in (io_invest, sh_invest)))
        marker, arc = render_bodies(snapshot, StormStyle(), required_groups={
            "nhc", "jtwc_west", "jtwc_indian", "jtwc_south"})
        self.assertIn(b'"Invest 96A"', marker)
        self.assertNotIn(b'   4.00   57.00', arc)

    def test_jtwc_rss2_default_namespace_preserves_snapshot(self):
        baseline = MappedFetcher()
        namespaced = MappedFetcher()
        plain = baseline.payloads[JTWC_RSS]
        rss = plain.replace(b'<rss version="2.0">',
                            b'<rss version="2.0" xmlns="http://backend.userland.com/rss2">', 1)
        self.assertNotEqual(rss, plain)
        namespaced.payloads[JTWC_RSS] = rss
        self.assertEqual(parse_jtwc_rss(rss), parse_jtwc_rss(plain))
        self.assertEqual(collect_snapshot(namespaced, now=NOW),
                         collect_snapshot(baseline, now=NOW))
        self.assertEqual(namespaced.calls, baseline.calls)
        settings = self.config("StormCheckIntervalSeconds=0\n")
        published = run(self.fs, settings, fetcher=namespaced, now=NOW)
        self.assertEqual((published.outcome, published.count), ("changed", 5))
        self.assertIn(b'"Champi"', self.fs.read(settings.storm.marker))
        self.assertNotIn(b"color=Red", self.fs.read(settings.labels))

    def test_jtwc_rss2_namespace_does_not_widen_allowed_sources_or_freshness(self):
        fetcher = MappedFetcher()
        rss = fetcher.payloads[JTWC_RSS].replace(
            b'<rss version="2.0">', b'<rss version="2.0" xmlns="http://backend.userland.com/rss2">', 1)
        for rejected in (rss.replace(b"http://backend.userland.com/rss2", b"https://example.invalid/rss2"),
                         rss.replace(b'version="2.0"', b'version="1.0"', 1)):
            with self.assertRaisesRegex(FeedError, "RSS root is invalid"):
                parse_jtwc_rss(rejected)
        with self.assertRaisesRegex(FeedError, "lacks worldwide coverage"):
            parse_jtwc_rss(rss.replace(b"<channel>", b'<channel xmlns="">', 1))
        with self.assertRaisesRegex(FeedError, "outside official JTWC products"):
            parse_jtwc_rss(rss.replace(JTWC.encode(), b"https://example.invalid/jtwc/products/", 1))
        fetcher.payloads[JTWC_RSS] = rss
        with self.assertRaisesRegex(FeedError, "jtwc_west RSS is stale"):
            collect_provider("jtwc", fetcher, now=NOW + 13 * 3600)
        self.assertEqual(fetcher.calls, [JTWC_RSS])

    def test_nhc_stale_or_past_forecast_fails_and_keeps_last_good_files(self):
        path = NHC_ATCF + "aid_public/aep212026.dat.gz"
        original = gzip.decompress((FIXTURES / "nhc-aid-selected.gz").read_bytes())
        stale = gzip.compress(original.replace(b"2026101900", b"2026100100"))
        index_at = datetime(2026, 10, 19, 3, tzinfo=timezone.utc).timestamp()
        with self.assertRaisesRegex(FeedError, "cycle is stale"):
            parse_nhc_forecast(stale, "EP212026", index_at)
        short = gzip.compress(b"\n".join(
            line for line in original.splitlines()
            if line.split(b",")[5].strip() in {b"0", b"3"}) + b"\n")
        with self.assertRaisesRegex(FeedError, "no future positions"):
            parse_nhc_forecast(short, "EP212026", index_at + 3 * 3600)
        settings = self.config("StormCheckIntervalSeconds=0\n")
        first = run(self.fs, settings, fetcher=MappedFetcher(), now=NOW)
        self.assertEqual(first.outcome, "changed")
        marker, arc = self.fs.read(settings.storm.marker), self.fs.read(settings.storm.arc)
        fetcher = MappedFetcher()
        fetcher.payloads[path] = stale
        failed = run(self.fs, settings, fetcher=fetcher, now=NOW + 60)
        self.assertEqual(failed.outcome, "failed")
        self.assertEqual(failed.successful_at, NOW)
        self.assertEqual((self.fs.read(settings.storm.marker),
                          self.fs.read(settings.storm.arc)), (marker, arc))

    def test_nhc_forecast_exact_age_boundary_and_latest_eligible_cycle(self):
        def row(cycle, lead, lat):
            return f"EP, 21, {cycle}, 00, OFCL, {lead}, {lat}N, 1076W\n".encode()
        # Distinct positions identify the selected cycle. A future cycle must
        # not supersede the latest cycle at or before the current advisory.
        raw = b"".join(row(cycle, lead, lat) for cycle, lat in
                       (("2026101800", 180), ("2026101900", 190), ("2026102006", 200))
                       for lead in (0, 48))
        current = datetime(2026, 10, 20, tzinfo=timezone.utc).timestamp()
        body = gzip.compress(raw)
        base, forecast = parse_nhc_forecast(body, "EP212026", current)
        self.assertEqual((base.lat, base.at), (19.0, current - 86400))
        self.assertEqual(forecast[0].at, current + 86400)
        with self.assertRaisesRegex(FeedError, "cycle is stale"):
            parse_nhc_forecast(body, "EP212026", current + 1)

    def test_malformed_external_containers_and_url_are_feed_errors(self):
        # Valid gzip header followed by a deflate block with reserved BTYPE=3.
        corrupt_gzip = b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\xff\x07" + b"\x00" * 8
        with self.assertRaisesRegex(FeedError, "gzip is invalid"):
            parse_nhc_forecast(corrupt_gzip, "EP212026", NOW)
        with self.assertRaisesRegex(FeedError, "invalid JTWC product URL"):
            _jtwc_url(JTWC.replace(".mil/", ".mil:invalid/") + "wp2926web.txt")
        packed = BytesIO()
        with ZipFile(packed, "w", compression=ZIP_DEFLATED) as archive:
            archive.writestr("doc.kml", "<kml>external payload</kml>")
        damaged = bytearray(packed.getvalue())
        data_offset = 30 + int.from_bytes(damaged[26:28], "little") + int.from_bytes(damaged[28:30], "little")
        damaged[data_offset] = 7  # Reserved deflate BTYPE, inside a valid ZIP container.
        with self.assertRaisesRegex(FeedError, "KMZ is invalid"):
            parse_jtwc_kmz(bytes(damaged), None, "WP292026", "Champi")
        # The bounded ZIP reader can reject deflate, unsupported compression or
        # encryption before XML parsing. Normalize only that external boundary.
        for error in (zlib.error("invalid block"), NotImplementedError("compression"),
                      RuntimeError("encrypted member")):
            with self.subTest(error=type(error).__name__):
                with patch("totalmarker.storm_sources.ZipFile.open", side_effect=error):
                    with self.assertRaisesRegex(FeedError, "KMZ is invalid"):
                        parse_jtwc_kmz(packed.getvalue(), None, "WP292026", "Champi")

    def test_real_kmz_with_false_small_size_cannot_allocate_full_deflate_payload(self):
        import tracemalloc
        expanded=16*1024*1024
        packed=BytesIO()
        with ZipFile(packed,'w',compression=ZIP_DEFLATED) as archive:
            archive.writestr('doc.kml',b'0'*expanded)
        damaged=bytearray(packed.getvalue())
        # Lie consistently in local and central uncompressed-size fields while
        # retaining the real 16MiB deflate stream and its CRC. No fake ZIP reader.
        central=damaged.index(b'PK\x01\x02')
        damaged[22:26]=(1024).to_bytes(4,'little')
        damaged[central+24:central+28]=(1024).to_bytes(4,'little')
        body=bytes(damaged)
        with ZipFile(BytesIO(body)) as archive:
            self.assertEqual(archive.getinfo('doc.kml').file_size,1024)
        tracing=tracemalloc.is_tracing()
        if not tracing:
            tracemalloc.start()
        baseline=tracemalloc.get_traced_memory()[0]
        tracemalloc.reset_peak()
        try:
            with self.assertRaisesRegex(FeedError,'KMZ is invalid'):
                parse_jtwc_kmz(body,None,'WP292026','Champi')
            peak=tracemalloc.get_traced_memory()[1]-baseline
        finally:
            if not tracing:
                tracemalloc.stop()
        self.assertLess(peak,expanded,'Bounded parsing must not inflate the full lying member')

    def test_corrupt_forecast_records_failure_and_retains_last_good_pair(self):
        settings = self.config("StormCheckIntervalSeconds=0\n")
        first = run(self.fs, settings, fetcher=MappedFetcher(), now=NOW)
        self.assertEqual(first.outcome, "changed")
        before = (self.fs.read(settings.storm.marker), self.fs.read(settings.storm.arc))
        broken = MappedFetcher()
        broken.payloads[NHC_ATCF + "aid_public/aep212026.dat.gz"] = (
            b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\xff\x07" + b"\x00" * 8)
        failed = run(self.fs, settings, fetcher=broken, now=NOW + 60)
        self.assertEqual(failed.outcome, "failed")
        self.assertEqual(failed.successful_at, NOW)
        record = self.read_state(settings)["products"]["storm"]
        self.assertEqual(record["checked_at"], NOW + 60)
        self.assertIn("gzip is invalid", record["last_error"]["message"])
        self.assertEqual((self.fs.read(settings.storm.marker), self.fs.read(settings.storm.arc)), before)

    def test_rejected_capture_is_bounded_public_only_and_latest_only(self):
        settings = self.config("StormCheckIntervalSeconds=0\n")
        class Bodies:
            def fetch(self, url, **kwargs):
                return Response(200, {"authorization": "private-header"}, b"x" * 100000)
        capture = _SourceCapture(Bodies())
        for i in range(30):
            capture.fetch(NHC_INDEX)
        capture.fetch(JTWC + "abpwweb.txt")
        capture.fetch(JTWC + "abioweb.txt")
        for i in range(8):
            capture.fetch(NHC_INDEX)
        capture.fetch("https://user:secret@example.invalid/private?token=secret")
        capture.save(self.fs, settings, NOW)
        raw = self.fs.read(REJECT_CAPTURE)
        data = json.loads(raw)
        self.assertLessEqual(len(raw), 384 * 1024)
        self.assertEqual(len(data["responses"]), 32)
        self.assertEqual(data["omitted_responses"], 9)
        self.assertEqual(sum(r["captured_bytes"] for r in data["responses"]), CAPTURE_TOTAL_LIMIT)
        self.assertTrue(all(r["captured_bytes"] <= CAPTURE_BODY_LIMIT for r in data["responses"]))
        self.assertTrue(all(r["truncated"] for r in data["responses"]))
        self.assertEqual([r["captured_bytes"] for r in data["responses"][30:32]],
                         [CAPTURE_BODY_LIMIT, CAPTURE_BODY_LIMIT])
        self.assertEqual(data["responses"][0]["sha256"], hashlib.sha256(b"x" * 100000).hexdigest())
        self.assertNotIn(b"private-header", raw)
        self.assertNotIn(b"secret", raw)
        # Normal success and subsequent cache hits must retain failure evidence.
        self.assertEqual(run(self.fs, settings, fetcher=MappedFetcher(), now=NOW).outcome, "changed")
        cached = replace(settings, storm=replace(settings.storm, interval=3600))
        self.assertEqual(run(self.fs, cached, fetcher=MappedFetcher(), now=NOW + 1).outcome, "unchanged")
        self.assertEqual(self.fs.read(REJECT_CAPTURE), raw)
        # A later rejection atomically replaces, rather than accumulates, data.
        later = _SourceCapture(Bodies())
        later.fetch(JTWC_RSS)
        later.save(self.fs, settings, NOW + 2)
        replacement = json.loads(self.fs.read(REJECT_CAPTURE))
        self.assertEqual(replacement["at"], NOW + 2)
        self.assertEqual(len(replacement["responses"]), 1)

    def test_rejected_capture_refuses_output_collisions_and_contained_aliases(self):
        settings = self.config()
        capture = _SourceCapture(MappedFetcher())
        capture.fetch(NHC_INDEX)
        # Every configured output and journal is protected, including disabled
        # products and case aliases on case-insensitive installation volumes.
        examples = [replace(settings, state=REJECT_CAPTURE),
                    replace(settings, log=REJECT_CAPTURE.upper()),
                    replace(settings, norad=replace(settings.norad, satellite=REJECT_CAPTURE)),
                    replace(settings, eclipse=replace(settings.eclipse, journal=REJECT_CAPTURE)),
                    replace(settings, labels=".state/totalmarker")]
        for configured in examples:
            with self.subTest(configured=configured.state):
                capture.save(self.fs, configured, NOW)
                self.assertIsNone(self.fs.read(REJECT_CAPTURE))
        self.fs.write("markers/keep", b"last-good")
        target = self.root / REJECT_CAPTURE
        target.parent.mkdir(parents=True, exist_ok=True)
        target.symlink_to(self.root / "markers/keep")
        capture.save(self.fs, settings, NOW)
        self.assertEqual(self.fs.read("markers/keep"), b"last-good")
        self.assertTrue(target.is_symlink())

    def test_capture_storage_failure_preserves_primary_failure(self):
        settings = self.config("StormCheckIntervalSeconds=0\n")
        original = self.fs.write
        def guarded(path, body, **kwargs):
            if str(path) == REJECT_CAPTURE:
                raise StorageError("capture cannot be written")
            return original(path, body, **kwargs)
        broken = MappedFetcher()
        broken.payloads[NHC_INDEX] = b"not-json"
        with patch.object(self.fs, "write", side_effect=guarded):
            failed = run(self.fs, settings, fetcher=broken, now=NOW)
        self.assertEqual(failed.outcome, "failed")
        self.assertIn("Storm NHC active index is invalid JSON", failed.message)
        self.assertEqual(self.read_state(settings)["products"]["storm"]["last_error"]["message"],
                         failed.message)

    def test_capture_optional_path_oserror_preserves_primary_failure(self):
        settings = self.config("StormCheckIntervalSeconds=0\n")
        # A disabled product's unusable configured path is irrelevant to this
        # failed storm refresh. Collision inspection must remain best effort.
        self.fs.write("satellites/block", b"regular file")
        settings = replace(settings, norad=replace(settings.norad,
                                                   satellite="satellites/block/item"))
        broken = MappedFetcher()
        broken.payloads[NHC_INDEX] = b"not-json"
        failed = run(self.fs, settings, fetcher=broken, now=NOW)
        self.assertEqual(failed.outcome, "failed")
        self.assertIn("Storm NHC active index is invalid JSON", failed.message)
        self.assertEqual(self.read_state(settings)["products"]["storm"]["last_error"]["message"],
                         failed.message)
        self.assertEqual(self.fs.read("satellites/block"), b"regular file")

    def test_jtwc_warning_adjacent_month_year_and_leap_day(self):
        for year, observed_day, rss_month, forecast_day in (
                (2023, "282100Z", 3, "010900Z"),
                (2024, "292100Z", 3, "010900Z"),
                (2023, "312100Z", 1, "010900Z")):
            with self.subTest(year=year, observed_day=observed_day):
                rss_year = year + (rss_month == 1)
                rss_at = datetime(rss_year, rss_month, 1, 0,
                                  tzinfo=timezone.utc).timestamp()
                bulletin = ("SUBJ/TROPICAL CYCLONE 07B (SEVEN) WARNING NR 002//\n"
                            "WARNING POSITION:\n"
                            f"{observed_day} --- NEAR 20.3N 88.9E\n"
                            "MAX SUSTAINED WINDS - 035 KT\n"
                            "FORECASTS:\n12 HRS, VALID AT:\n"
                            f"{forecast_day} --- 21.9N 90.2E\n").encode()
                current, _, _, forecast, _ = parse_jtwc_warning(
                    bulletin, f"IO07{year}", rss_at)
                expected = datetime(year, 2 if rss_month == 3 else 12,
                                    int(observed_day[:2]), 21,
                                    tzinfo=timezone.utc).timestamp()
                self.assertEqual(current.at, expected)
                self.assertEqual(forecast[0].at, expected + 12 * 3600)

    def test_jtwc_observations_after_season_boundary_reject_previous_season(self):
        # Synthetic contract checks only: no claim about provider continuity
        # conventions or permission to accept old-season identities.
        for basin, code, year, month in (("WP", "02W", 2027, 1),
                                         ("IO", "02B", 2027, 1),
                                         ("SH", "02S", 2027, 7)):
            season = year + (basin == "SH")
            rss_at = datetime(year, month, 1, 3, tzinfo=timezone.utc).timestamp()
            warning = (f"SUBJ/TROPICAL CYCLONE {code} (TWO) WARNING NR 002//\n"
                       "WARNING POSITION:\n010000Z --- NEAR 10.0N 80.0E\n"
                       "FORECASTS:\n12 HRS, VALID AT:\n011200Z --- NEAR 11.0N 81.0E\n").encode()
            with self.subTest(basin=basin, boundary=(year, month)):
                current = parse_jtwc_warning(warning, basin+"02"+str(season), rss_at)[0]
                self.assertEqual(current.at, rss_at - 3 * 3600)
                with self.assertRaisesRegex(FeedError, "warning season disagrees with RSS"):
                    parse_jtwc_warning(warning, basin+"02"+str(season-1), rss_at)

    def test_synthetic_final_warning_without_forecast_keeps_entire_last_good_layer(self):
        settings = self.config("StormCheckIntervalSeconds=0\n")
        first = run(self.fs, settings, fetcher=MappedFetcher(), now=NOW)
        self.assertEqual(first.outcome, "changed")
        saved = (self.fs.read(settings.storm.marker), self.fs.read(settings.storm.arc))
        broken = MappedFetcher()
        path = JTWC + "wp2926web.txt"
        original = broken.payloads[path]
        self.assertIn(b"FORECASTS:", original)
        # Deliberately synthetic: preserve a real observed position but omit
        # all future points, as a possible final product might do.
        broken.payloads[path] = original.split(b"FORECASTS:", 1)[0] + b"FINAL WARNING\n"
        failed = run(self.fs, settings, fetcher=broken, now=NOW + 60)
        self.assertEqual(failed.outcome, "failed")
        self.assertIn("Storm JTWC warning lacks issued forecast points", failed.message)
        self.assertEqual(failed.successful_at, NOW)
        self.assertEqual((self.fs.read(settings.storm.marker), self.fs.read(settings.storm.arc)), saved)

    def test_explicit_null_nhc_forecast_is_accepted_without_fetching_a_deck(self):
        fetcher = MappedFetcher()
        index = json.loads(fetcher.payloads[NHC_INDEX])
        index["activeStorms"][0]["forecastTrack"] = None
        fetcher.payloads[NHC_INDEX] = json.dumps(index).encode()
        forecast_url = NHC_ATCF + "aid_public/aep212026.dat.gz"
        del fetcher.payloads[forecast_url]  # An accidental request must fail.
        snapshot = collect_snapshot(fetcher, now=NOW)
        storm = next(storm for storm in snapshot.storms if storm.id == "EP212026")
        self.assertEqual((storm.forecast_status, storm.forecast_base, storm.forecast),
                         ("not_issued", None, ()))
        self.assertNotIn(forecast_url, fetcher.calls)
        marker, arc = render_bodies(snapshot, StormStyle(), required_groups={
            "nhc", "jtwc_west", "jtwc_indian", "jtwc_south"})
        self.assertIn(b'Trudy', marker)
        self.assertTrue(arc)  # Other storms and observed history remain valid.

    def test_kmz_identity_mismatch_or_ambiguity_keeps_last_good_pair(self):
        settings = self.config("StormCheckIntervalSeconds=0\n")
        first = run(self.fs, settings, fetcher=MappedFetcher(), now=NOW)
        self.assertEqual(first.outcome, "changed")
        marker, arc = self.fs.read(settings.storm.marker), self.fs.read(settings.storm.arc)
        label = self.fs.read(settings.labels)
        original = MappedFetcher().payloads[JTWC + "sh0127.kmz"]

        def altered_kmz(change):
            with ZipFile(BytesIO(original)) as archive:
                root = ET.fromstring(archive.read("doc.kml"))
            ns = "{http://www.opengis.net/kml/2.2}"
            document = root.find(ns + "Document")
            folder = document.find(ns + "Folder")
            change(document, folder, ns)
            output = BytesIO()
            with ZipFile(output, "w") as archive:
                archive.writestr("doc.kml", ET.tostring(root))
            return output.getvalue()

        def missing_description(document, folder, ns):
            folder.find(ns + "description").text = ""

        def other_name(document, folder, ns):
            folder.find(ns + "name").text = "OTHER"
            folder.find(ns + "description").text = (
                folder.find(ns + "description").text.replace("WATI", "OTHER"))

        def wrong_code(document, folder, ns):
            description = folder.find(ns + "description")
            description.text = description.text.replace("01P", "02P")

        def ambiguous_header(document, folder, ns):
            description = folder.find(ns + "description")
            description.text += " " + description.text

        def ambiguous_folder(document, folder, ns):
            document.append(ET.fromstring(ET.tostring(folder)))

        for source, payload in (
                ("sh0127.kmz", MappedFetcher().payloads[JTWC + "wp2926.kmz"]),
                ("wp2926.kmz", original),
                ("sh0127.kmz", altered_kmz(missing_description)),
                ("sh0127.kmz", altered_kmz(other_name)),
                ("sh0127.kmz", altered_kmz(wrong_code)),
                ("sh0127.kmz", altered_kmz(ambiguous_header)),
                ("sh0127.kmz", altered_kmz(ambiguous_folder))):
            with self.subTest(source=source, digest=hashlib.sha256(payload).hexdigest()):
                fetcher = MappedFetcher()
                fetcher.payloads[JTWC + source] = payload
                failed = run(self.fs, settings, fetcher=fetcher, now=NOW + 60)
                self.assertEqual(failed.outcome, "failed")
                self.assertEqual(failed.successful_at, NOW)
                self.assertEqual((self.fs.read(settings.storm.marker),
                                  self.fs.read(settings.storm.arc),
                                  self.fs.read(settings.labels)), (marker, arc, label.replace(b"color=Green", b"color=Red")))
        valid = run(self.fs, settings, fetcher=MappedFetcher(), now=NOW + 120)
        self.assertEqual(valid.outcome, "unchanged")
        self.assertEqual(valid.successful_at, NOW + 120)

    def test_missing_or_corrupt_global_source_cannot_become_empty_success(self):
        for url, raw in [(JTWC_RSS, b"<rss/>"),
                         (JTWC + "sh0127.kmz", b"not a zip"),
                         (NHC_INDEX, b'{}'),
                         (JTWC + "abioweb.txt", b"missing")]:
            fetcher = MappedFetcher()
            fetcher.payloads[url] = raw
            with self.subTest(url=url), self.assertRaises(FeedError):
                collect_snapshot(fetcher, now=NOW)
        with self.assertRaisesRegex(FeedError, "confirm an empty"):
            parse_jtwc_rss(empty_rss().replace(b"No active", b"Unknown"))
        self.assertEqual(parse_jtwc_rss(empty_rss().replace(b"abioweb.txt", b"missing.txt")),
                         parse_jtwc_rss(empty_rss()))

    def test_explicit_empty_at_both_official_indexes_is_valid(self):
        fetcher = MappedFetcher()
        fetcher.payloads[NHC_INDEX] = b'{"activeStorms":[]}'
        fetcher.payloads[JTWC_RSS] = empty_rss()
        fetcher.payloads[JTWC + "abioweb.txt"] = empty_advisory("abio")
        fetcher.payloads[JTWC + "abpwweb.txt"] = empty_advisory("abpw")
        result = collect_snapshot(fetcher, now=NOW)
        self.assertEqual(result.storms, ())
        self.assertEqual(len(fetcher.calls), 4)

    def test_wrong_season_and_stale_categories_fail_closed(self):
        fetcher = MappedFetcher()
        fetcher.payloads[JTWC_RSS] = fetcher.payloads[JTWC_RSS].replace(
            b"sh0127web.txt", b"sh0126web.txt")
        with self.assertRaises(FeedError):
            collect_snapshot(fetcher, now=NOW)
        fetcher = MappedFetcher()
        with self.assertRaisesRegex(FeedError, "stale"):
            collect_snapshot(fetcher, now=NOW + 48 * 3600)

    def test_cache_hit_refreshes_successful_time_without_fetching(self):
        settings = self.config("StormCheckIntervalSeconds=3600\n")
        first = run(self.fs, settings, fetcher=MappedFetcher(), now=NOW)
        self.assertEqual(first.outcome, "changed")
        before_marker = self.fs.read(settings.storm.marker)
        before_arc = self.fs.read(settings.storm.arc)
        fetcher = MappedFetcher()
        result = run(self.fs, settings, fetcher=fetcher, now=NOW + 60)
        self.assertEqual(result.outcome, "unchanged")
        self.assertEqual(fetcher.calls, [])
        self.assertEqual((result.installed_at, result.successful_at), (NOW, NOW + 60))
        self.assertEqual(self.fs.read(settings.storm.marker), before_marker)
        self.assertEqual(self.fs.read(settings.storm.arc), before_arc)
        self.assertIn(legacy_time(NOW + 60), self.fs.read(settings.labels).decode())

    def test_runtime_change_unchanged_failure_and_valid_empty(self):
        settings = self.config("StormCheckIntervalSeconds=0\n")
        fetcher = MappedFetcher()
        old = '-53 -12 "Cloud Map Last Updated UNKNOWN" color=Red image=none position=pixel\n'
        self.fs.write(settings.labels, old.encode())
        first = run(self.fs, settings, fetcher=fetcher, now=NOW)
        self.assertEqual((first.outcome, first.count), ("changed", 5))
        marker1 = self.fs.read(settings.storm.marker)
        arc1 = self.fs.read(settings.storm.arc)
        label1 = self.fs.read(settings.labels).decode()
        self.assertIn('"Champi"', marker1.decode())
        self.assertIn('"Invest 96A"', marker1.decode())
        self.assertIn('"Invest 93S"', marker1.decode())
        self.assertIn('color=SkyBlue', arc1.decode())
        self.assertIn(f'-68 -13 "Storm Information Last Updated {legacy_time(NOW)}"',
                      label1)
        again = run(self.fs, settings, fetcher=MappedFetcher(), now=NOW + 60)
        self.assertEqual(again.outcome, "unchanged")
        self.assertEqual((again.installed_at, again.successful_at), (NOW, NOW + 60))
        label_after_again = self.fs.read(settings.labels).decode()
        self.assertIn(legacy_time(NOW + 60), label_after_again)
        broken = MappedFetcher()
        broken.payloads[JTWC + "sh0127.kmz"] = b"broken"
        failed = run(self.fs, settings, fetcher=broken, now=NOW + 120)
        self.assertEqual(failed.outcome, "failed")
        self.assertEqual(self.fs.read(settings.storm.marker), marker1)
        self.assertEqual(self.fs.read(settings.storm.arc), arc1)
        self.assertEqual(failed.successful_at, NOW + 60)
        self.assertEqual(self.fs.read(settings.labels).decode(),
                         label_after_again.replace("color=Green", "color=Red"))
        bad_advisory = MappedFetcher()
        bad_advisory.payloads[JTWC + "abioweb.txt"] = b"broken"
        failed = run(self.fs, settings, fetcher=bad_advisory, now=NOW + 150)
        self.assertEqual(failed.outcome, "failed")
        self.assertEqual(self.fs.read(settings.storm.marker), marker1)
        self.assertEqual(self.fs.read(settings.storm.arc), arc1)
        self.assertEqual(failed.successful_at, NOW + 60)
        self.assertEqual(self.fs.read(settings.labels).decode(),
                         label_after_again.replace("color=Green", "color=Red"))
        empty = MappedFetcher()
        empty.payloads[NHC_INDEX] = b'{"activeStorms":[]}'
        empty.payloads[JTWC_RSS] = empty_rss()
        empty.payloads[JTWC + "abioweb.txt"] = empty_advisory("abio")
        empty.payloads[JTWC + "abpwweb.txt"] = empty_advisory("abpw")
        cleared = run(self.fs, settings, fetcher=empty, now=NOW + 180)
        self.assertEqual((cleared.outcome, cleared.count), ("changed", 0))
        self.assertNotIn('"Champi"', self.fs.read(settings.storm.marker).decode())
        self.assertNotIn('color=SkyBlue', self.fs.read(settings.storm.arc).decode())
        self.assertIn(legacy_time(NOW + 180), self.fs.read(settings.labels).decode())

    def test_successful_execution_age_survives_failure_and_other_product_refresh(self):
        settings = self.config("StormCheckIntervalSeconds=0\n")
        fetcher = MappedFetcher()
        fetcher.payloads[JTWC + "abioweb.txt"] = LIVE_ABIO.read_bytes()
        warning = settings.storm.warning
        snapshot = collect_snapshot(fetcher, now=LIVE_NOW)
        lanes = {lane: replace(part, valid_until_at=LIVE_NOW + 60 + 4 * warning)
                 for lane, part in snapshot.providers}
        def provide(lane, *args, **kwargs):
            return lanes[lane]
        self.assertLess(snapshot.oldest_source_at, LIVE_NOW - 2 * warning)

        with patch("totalmarker.features.storm.collect_provider", side_effect=provide):
            changed = run(self.fs, settings, now=LIVE_NOW)
        self.assertEqual(changed.outcome, "changed")
        marker = self.fs.read(settings.storm.marker)
        arc = self.fs.read(settings.storm.arc)
        first_record = self.read_state(settings)["products"]["storm"]
        self.assertEqual(first_record["installed_at"], LIVE_NOW)
        self.assertEqual(first_record["source_at"], snapshot.oldest_source_at)
        label = self.fs.read(settings.labels).decode()
        row = next(line for line in label.splitlines() if "Storm Information" in line)
        self.assertIn(legacy_time(LIVE_NOW), row)
        self.assertIn("color=Green", row)

        with patch("totalmarker.features.storm.collect_provider", side_effect=provide):
            unchanged = run(self.fs, settings, now=LIVE_NOW + 60)
        self.assertEqual(unchanged.outcome, "unchanged")
        unchanged_record = self.read_state(settings)["products"]["storm"]
        self.assertEqual(unchanged_record["installed_at"], LIVE_NOW)
        self.assertEqual(unchanged_record["source_at"], snapshot.oldest_source_at)
        self.assertEqual(unchanged_record["fetched_at"], LIVE_NOW + 60)
        self.assertEqual(unchanged_record["successful_at"], LIVE_NOW + 60)
        self.assertIn(legacy_time(LIVE_NOW + 60), self.fs.read(settings.labels).decode())

        run_clouds(self.fs, settings, label_only=True,
                   now=LIVE_NOW + 60 + warning + 1)
        refreshed = self.fs.read(settings.labels).decode()
        row = next(line for line in refreshed.splitlines() if "Storm Information" in line)
        self.assertIn(legacy_time(LIVE_NOW + 60), row)
        self.assertIn("color=Yellow", row)
        self.assertEqual(self.read_state(settings)["products"]["storm"]["installed_at"],
                         LIVE_NOW)

        with patch("totalmarker.features.storm.collect_provider",
                   side_effect=FeedError("synthetic source failure")):
            failed = run(self.fs, settings, now=LIVE_NOW + 60 + 2 * warning + 1)
        self.assertEqual(failed.outcome, "failed")
        final_record = self.read_state(settings)["products"]["storm"]
        self.assertEqual(final_record["installed_at"], LIVE_NOW)
        self.assertEqual(final_record["source_at"], snapshot.oldest_source_at)
        self.assertEqual(final_record["fetched_at"], LIVE_NOW + 60)
        self.assertEqual(final_record["successful_at"], LIVE_NOW + 60)
        self.assertEqual(self.fs.read(settings.storm.marker), marker)
        self.assertEqual(self.fs.read(settings.storm.arc), arc)
        row = next(line for line in self.fs.read(settings.labels).decode().splitlines()
                   if "Storm Information" in line)
        self.assertIn(legacy_time(LIVE_NOW + 60), row)
        self.assertIn("color=Red", row)

    def test_partial_two_file_publication_recovers_both_outputs(self):
        settings = self.config()
        publisher = StormPublisher(self.fs, settings)
        state = load_state(self.fs, settings.state)
        marker = b"# storm marker\n1 2 \"Test\"\n"
        arc = b"# storm arc\n1 2 3 4 color=Blue\n"
        state["products"]["storm"] = {
            "marker_sha256": hashlib.sha256(marker).hexdigest(),
            "arc_sha256": hashlib.sha256(arc).hexdigest()}
        original_write = self.fs.write
        failed_once = False

        def fail_arc(path, data, **kwargs):
            nonlocal failed_once
            if path == settings.storm.arc and not failed_once:
                failed_once = True
                raise StorageError("simulated interruption")
            return original_write(path, data, **kwargs)

        self.fs.write = fail_arc
        with self.assertRaises(StorageError):
            publisher.publish(state, "label\n", marker=marker, arc=arc)
        self.fs.write = original_write
        self.assertIsNotNone(self.fs.read(settings.storm.journal))
        recover_pending(self.fs, settings)
        self.assertEqual(self.fs.read(settings.storm.marker), marker)
        self.assertEqual(self.fs.read(settings.storm.arc), arc)
        self.assertEqual(self.fs.read(settings.labels), b"label\n")
        self.assertIsNone(self.fs.read(settings.storm.journal))
