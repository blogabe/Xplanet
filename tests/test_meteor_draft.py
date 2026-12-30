from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
from io import StringIO
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from totalmarker import health
from totalmarker.errors import ConfigError, FeedError, StorageError
from totalmarker.features.quake import run as refresh_quake
from totalmarker.features.storm import run as refresh_storm
from totalmarker.http import Fetcher
from totalmarker.state import load_meteor_state, load_state
from tests.support import ScriptedTransport
from tests.support_storm import MappedFetcher, NOW as STORM_NOW
from tests.test_quake import NOW as QUAKE_NOW, feature, feed, response
from totalmarker.features import meteor as draft
from totalmarker.meteor_model import (CATALOG_PATH, DARK, HIGH, IRIS, IRIS_DIM, IRIS_LABEL,
                                      _lat_lon, boundary, dot, earth_vectors, leading_edge,
                                      load_catalog, parse_catalog, render, short_segment, vector)
from totalmarker.paths import RootFS
from totalmarker.config import load
from totalmarker.meteor_frame import frame_args
from totalmarker.santa_wallpaper import run as run_frame
import tomllib
from totalmarker.meteor_model import load_for_time

PEAK = datetime(2026, 12, 14, 7, tzinfo=timezone.utc)


class MeteorGeometryTests(unittest.TestCase):
    def test_catalog_validation_and_activity_boundary(self):
        catalog = load_catalog()
        gem, urs = catalog.showers
        self.assertEqual((gem.name, gem.ra_deg, gem.dec_deg), ("Geminids", 112, 33))
        self.assertEqual(catalog.active_at(gem.active_from - timedelta(microseconds=1)), ())
        self.assertEqual(catalog.active_at(gem.active_from), (gem,))
        self.assertEqual((urs.name, urs.ra_deg, urs.dec_deg), ("Ursids", 217, 76))
        self.assertEqual(urs.active_from, datetime(2026, 12, 17, tzinfo=timezone.utc))
        self.assertEqual(urs.active_until, datetime(2026, 12, 27, tzinfo=timezone.utc))
        self.assertEqual(catalog.active_at(urs.active_from - timedelta(microseconds=1)), (gem,))
        self.assertEqual(catalog.active_at(urs.active_from), (gem, urs))
        self.assertEqual(catalog.active_at(gem.active_until - timedelta(microseconds=1)), (gem, urs))
        self.assertEqual(catalog.active_at(gem.active_until), (urs,))
        self.assertEqual(catalog.active_at(urs.active_until - timedelta(microseconds=1)), (urs,))
        self.assertEqual(catalog.active_at(urs.active_until), ())
        with self.assertRaisesRegex(FeedError, "No reviewed"):
            render(catalog, PEAK.replace(year=2027))
        with self.assertRaisesRegex(FeedError, "timezone-aware"):
            render(catalog, PEAK.replace(tzinfo=None))
        raw = CATALOG_PATH.read_bytes()
        for old, invalid in ((b"schema = 1", b"schema = true"),
                             (b"ra_deg = 112.0", b"ra_deg = 360.0"),
                             (b"dec_deg = 33.0", b"dec_deg = nan"),
                             (b'"Geminids"', b'"bad#label"'),
                             (b"cal2026.pdf", b"cal2027.pdf"),
                             (b"2026-12-21T00:00:00Z", b"2026-12-21T00:00:00")):
            with self.subTest(invalid=invalid), self.assertRaises(FeedError):
                parse_catalog(raw.replace(old, invalid))

    def test_reviewed_edition_turnover_and_unavailable_year(self):
        for when in (PEAK.replace(day=31), datetime(2027, 1, 1, tzinfo=timezone.utc)):
            calendar = load_for_time(when)
            self.assertEqual([row.name for row in calendar.active_at(when)], ["Quadrantids"])
        with self.assertRaisesRegex(FeedError, "No reviewed"):
            load_for_time(PEAK.replace(year=2028))

    def test_same_utc_renders_same_pair_and_next_frame_moves(self):
        catalog = load_catalog()
        first = render(catalog, PEAK)
        self.assertEqual(first, render(catalog, PEAK.astimezone(timezone(timedelta(hours=-8)))))
        later = render(catalog, PEAK + timedelta(hours=3))
        self.assertNotEqual(first.markers.splitlines()[1], later.markers.splitlines()[1])
        self.assertIn(IRIS_LABEL.encode(), first.markers)
        self.assertIn(b" fontrole=accent", first.markers)
        self.assertNotIn(b" fontsize=23", first.markers)
        self.assertIn(IRIS.encode(), first.arcs)
        self.assertIn(IRIS_DIM.encode(), first.arcs)
        self.assertEqual(first.count, 1)

    def test_all_showers_use_accent_role_without_a_numeric_size(self):
        for instant in (PEAK, datetime(2027, 1, 4, 3, 30, tzinfo=timezone.utc)):
            overlay = render(load_for_time(instant), instant)
            self.assertIsNotNone(overlay)
            for row in overlay.markers.splitlines()[1:]:
                self.assertIn(b" fontrole=accent", row)
                self.assertNotIn(b" fontsize=", row)

    def test_tapered_edge_has_valid_geometry_across_dateline(self):
        crossed = False
        for hour in (4, 7, 9, 10, 14, 17, 20):
            radiant, dark = earth_vectors(PEAK.replace(hour=hour), 112, 33)
            head = leading_edge(radiant, dark)
            self.assertIsNotNone(head)
            lat, lon = _lat_lon(head)
            self.assertAlmostEqual(min(dot(head, radiant) - HIGH, dot(head, dark) - DARK), 0.0, places=6)
            inside = vector(lat, lon + 0.1)
            outside = vector(lat, lon - 0.1)
            self.assertGreater(min(dot(inside, radiant) - HIGH, dot(inside, dark) - DARK), 0)
            self.assertLess(min(dot(outside, radiant) - HIGH, dot(outside, dark) - DARK), 0)
            edges = (*boundary(radiant, HIGH, dark, DARK), *boundary(dark, DARK, radiant, HIGH))
            chosen = tuple(short_segment(head, edges))
            self.assertEqual({width for _, _, _, width in chosen}, {2, 3})
            for start, end, _, _ in chosen:
                for point in (start, end):
                    self.assertGreaterEqual(dot(point, radiant), HIGH - 1e-8)
                    self.assertGreaterEqual(dot(point, dark), DARK - 1e-8)
                crossed |= abs(_lat_lon(start)[1] - _lat_lon(end)[1]) > 180
        self.assertTrue(crossed, "expected a short spherical segment crossing ±180°")


class MeteorDraftTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.root = Path(directory).resolve()
        self.fs = RootFS(self.root)
        self.settings = load(self.fs)

    def refresh(self, at=PEAK, enable=True, **kwargs):
        settings = replace(self.settings, meteor=replace(self.settings.meteor, enabled=enable))
        return draft.refresh(self.fs, settings, scene_time=at, **kwargs)

    def pair(self):
        return self.fs.read(draft.MARKER), self.fs.read(draft.ARC)

    def test_first_run_and_active_to_inactive_and_disable(self):
        self.assertEqual(self.refresh(enable=False).outcome, "unchanged")
        self.assertEqual(self.pair(), (None, None))
        self.assertEqual(self.refresh(PEAK.replace(day=3)).outcome, "unchanged")
        self.assertEqual(self.pair(), (None, None))
        self.assertEqual(self.refresh().outcome, "changed")
        first = self.pair()
        self.assertTrue(all(first))
        self.assertEqual(self.refresh().outcome, "unchanged")
        self.assertEqual(self.pair(), first)
        self.assertEqual(self.refresh(PEAK.replace(day=22)).outcome, "changed")
        self.assertIn(b'"Ursids"', self.pair()[0])
        self.assertNotIn(b'"Geminids"', self.pair()[0])
        self.assertEqual(self.refresh(PEAK.replace(day=27)).outcome, "removed")
        self.assertEqual(self.pair(), (None, None))
        self.assertEqual(self.refresh().outcome, "changed")
        self.assertEqual(self.refresh(enable=False).outcome, "removed")
        self.assertEqual(self.pair(), (None, None))
        self.assertIsNone(self.fs.read(draft.JOURNAL))

    def test_failed_input_retains_only_verified_pair_for_same_clock(self):
        def unavailable():
            raise FeedError("test catalog unavailable")

        self.assertEqual(self.refresh(catalog_reader=unavailable).outcome, "failed")
        self.assertEqual(self.pair(), (None, None))
        self.refresh()
        pair = self.pair()
        failure = self.refresh(catalog_reader=unavailable)
        self.assertEqual(failure.outcome, "failed")
        self.assertIn("retained", failure.message)
        self.assertEqual(self.pair(), pair)
        failure = self.refresh(PEAK + timedelta(seconds=1), catalog_reader=unavailable)
        self.assertEqual(failure.outcome, "failed")
        self.assertIn("withdrawn", failure.message)
        self.assertEqual(self.pair(), (None, None))

    def test_recover_interrupted_pair_write_even_on_first_run(self):
        write = self.fs.write

        def interrupt(path, data, **kwargs):
            if path == draft.ARC:
                raise StorageError("test interrupted paired write")
            write(path, data, **kwargs)

        with patch.object(self.fs, "write", side_effect=interrupt), self.assertRaises(StorageError):
            self.refresh()
        self.assertIsNotNone(self.fs.read(draft.JOURNAL))
        self.assertTrue(self.pair()[0])
        self.assertIsNone(self.pair()[1])
        self.assertEqual(self.refresh().outcome, "unchanged")
        want = render(load_catalog(), PEAK)
        self.assertEqual(self.pair(), (want.markers, want.arcs))
        self.assertIsNone(self.fs.read(draft.JOURNAL))

    def interrupt_publication(self, target, action):
        write = self.fs.write

        def interrupt(path, data, **kwargs):
            if path == target:
                raise StorageError("test interrupted publication")
            write(path, data, **kwargs)

        with patch.object(self.fs, "write", side_effect=interrupt), self.assertRaises(StorageError):
            action()

    def quake(self):
        result = refresh_quake(self.fs, self.settings, now=QUAKE_NOW,
                               fetcher=Fetcher(ScriptedTransport(response(feed(feature())))))
        self.assertEqual(result.outcome, "changed")

    def storm(self):
        result = refresh_storm(self.fs, self.settings, now=STORM_NOW, fetcher=MappedFetcher())
        self.assertEqual(result.outcome, "changed")

    def test_delayed_meteor_recovery_cannot_restore_old_feed_records(self):
        self.interrupt_publication(draft.ARC, self.refresh)
        self.quake()
        self.storm()
        shared = self.fs.read(self.settings.state)
        self.assertEqual(self.refresh().outcome, "unchanged")
        self.assertEqual(self.fs.read(self.settings.state), shared)
        self.assertEqual(set(load_state(self.fs, self.settings.state)["products"]), {"quake", "storm"})
        self.assertEqual(set(load_meteor_state(self.fs, self.settings.meteor.state)["products"]),
                         {"meteor"})
        self.assertIsNone(self.fs.read(draft.JOURNAL))

    def test_pending_storm_recovers_even_while_meteor_is_pending(self):
        self.interrupt_publication(draft.ARC, self.refresh)
        self.interrupt_publication(self.settings.storm.arc, self.storm)
        meteor_pending = self.fs.read(draft.JOURNAL)
        self.assertIsNotNone(self.fs.read(self.settings.storm.journal))
        self.quake()
        self.assertIsNone(self.fs.read(self.settings.storm.journal))
        self.assertEqual(self.fs.read(draft.JOURNAL), meteor_pending)
        self.assertIsNotNone(self.fs.read(self.settings.storm.arc))
        self.assertEqual(self.refresh().outcome, "unchanged")
        self.assertIsNone(self.fs.read(draft.JOURNAL))

    def test_corrupt_meteor_journal_is_preserved_without_blocking_feeds(self):
        self.fs.write(draft.JOURNAL, b"broken meteor journal")
        with self.assertRaisesRegex(StorageError, "invalid"):
            self.refresh()
        self.quake()
        self.storm()
        self.assertEqual(self.fs.read(draft.JOURNAL), b"broken meteor journal")
        self.assertEqual(self.pair(), (None, None))
        self.assertIsNone(self.fs.read(self.settings.meteor.state))

    def test_expired_catalog_is_quiet_per_frame_and_visible_in_health(self):
        self.refresh()
        settings = replace(self.settings, meteor=replace(self.settings.meteor, enabled=True))
        at = PEAK.replace(year=2028)
        self.assertEqual(self.refresh(at).outcome, "unavailable")
        self.assertEqual(self.pair(), (None, None))
        (self.root / "config").mkdir()
        scene = self.root / "config/earth.toml"
        scene.write_text('[layers]\nmarkers=["markers/meteor"]\narcs=["arcs/meteor"]\n')
        (self.root / "config/totalmarker.toml").write_text('[meteor_showers]\nenabled=true\n')
        args = ["--scene", str(scene), "--project-root", str(self.root), "--live"]
        stderr = StringIO()
        def render_without_meteors(argv, **_):
            copied = tomllib.loads(Path(argv[2]).read_text())
            self.assertEqual(copied["layers"], {"markers": [], "arcs": []})
            self.assertEqual(self.pair(), (None, None))

        with (redirect_stderr(stderr), patch(
            "totalmarker.santa_wallpaper.subprocess.run", side_effect=render_without_meteors
        ) as native):
            for second in (0, 1):
                run_frame(args, "/scratch/test-renderer", self.root, at + timedelta(seconds=second))
            self.assertEqual(native.call_count, 2)
        self.assertEqual(stderr.getvalue(), "")
        report = health.check(self.fs, settings, now=at.timestamp())
        self.assertEqual(health.format_report(report).count("No reviewed IMO calendar for 2028"), 1)
        self.assertIn("overlay is inactive", report["meteor_catalog_notice"])
        self.assertNotIn("meteor_catalog_notice",
                         health.check(self.fs, self.settings, now=at.timestamp()))
        self.assertNotIn("meteor_catalog_notice",
                         health.check(self.fs, settings, now=at.replace(year=2027).timestamp()))

    def test_health_reports_pending_meteor_recovery_without_replaying_it(self):
        before = health.check(self.fs, self.settings, now=STORM_NOW)
        self.interrupt_publication(draft.ARC, self.refresh)
        journal = self.fs.read(draft.JOURNAL)
        pending = health.check(self.fs, self.settings, now=STORM_NOW)
        self.assertIn("Pending meteor publication", pending["meteor_recovery_error"])
        self.assertIn("Meteor showers:", health.format_report(pending))
        self.assertIn("note\tMeteor showers:", health.format_dashboard(pending))
        self.assertEqual(health.exit_status(pending), 2)
        self.assertEqual(before["products"], pending["products"])
        self.assertEqual(self.fs.read(draft.JOURNAL), journal)
        self.assertIsNone(self.pair()[1])
        self.assertEqual(self.refresh().outcome, "unchanged")
        self.assertNotIn("meteor_recovery_error",
                         health.check(self.fs, self.settings, now=STORM_NOW))

    def test_foreign_peer_written_during_failure_blocks_recovery(self):
        write = self.fs.write

        def interrupt(path, data, **kwargs):
            if path == draft.ARC:
                raise StorageError("test interrupted paired write")
            write(path, data, **kwargs)

        with patch.object(self.fs, "write", side_effect=interrupt), self.assertRaises(StorageError):
            self.refresh()
        marker, _ = self.pair()
        self.fs.write(draft.ARC, b"personal arc")
        with self.assertRaisesRegex(StorageError, "unverified"):
            self.refresh()
        self.assertEqual(self.pair(), (marker, b"personal arc"))
        self.assertIsNotNone(self.fs.read(draft.JOURNAL))

    def test_recover_interrupted_removal(self):
        self.refresh()
        unlink = self.fs.unlink

        def interrupt(path, **kwargs):
            if path == draft.ARC:
                raise StorageError("test interrupted paired removal")
            unlink(path, **kwargs)

        with patch.object(self.fs, "unlink", side_effect=interrupt), self.assertRaises(StorageError):
            self.refresh(enable=False)
        self.assertIsNotNone(self.fs.read(draft.JOURNAL))
        self.assertIsNone(self.pair()[0])
        self.assertIsNotNone(self.pair()[1])
        self.assertEqual(self.refresh(enable=False).outcome, "unchanged")
        self.assertIsNone(self.fs.read(draft.JOURNAL))
        self.assertEqual(self.pair(), (None, None))

    def test_unverified_file_blocks_publish_or_remove_without_changing_peer(self):
        self.fs.write(draft.MARKER, b"custom")
        with self.assertRaisesRegex(StorageError, "unverified"):
            self.refresh()
        self.assertEqual(self.pair(), (b"custom", None))
        self.fs.unlink(draft.MARKER)
        self.refresh()
        marker, _ = self.pair()
        self.fs.write(draft.ARC, b"custom arc")
        with self.assertRaisesRegex(StorageError, "unverified"):
            self.refresh(enable=False)
        self.assertEqual(self.pair(), (marker, b"custom arc"))

    def test_output_symlink_is_never_followed(self):
        self.fs.write("markers/personal", b"custom")
        (self.root / draft.MARKER).symlink_to("personal")
        with self.assertRaisesRegex(StorageError, "Symlink"):
            self.refresh()
        self.assertEqual(self.fs.read("markers/personal"), b"custom")

    def test_enabled_meteor_refuses_unowned_regular_marker_before_rendering(self):
        self.fs.write(draft.MARKER, b"personal marker")
        with patch.object(draft, "render", side_effect=AssertionError(
                "Unowned output must be refused before rendering")) as render:
            with self.assertRaisesRegex(StorageError, "unverified meteor output"):
                self.refresh()
        render.assert_not_called()
        self.assertEqual(self.pair(), (b"personal marker", None))


    def test_default_off_preserves_existing_custom_output(self):
        (self.root / "config").mkdir()
        (self.root / "config/totalmarker.toml").write_bytes(b'[storm]\narc_output="arcs/meteor"\n')
        self.fs.write(draft.ARC, b"custom storm arc")
        (self.root / "config/earth.toml").write_bytes(b'[layers]\narcs=["arcs/meteor"]\n')
        settings = load(self.fs, "config/totalmarker.toml")
        self.assertEqual(settings.storm.arc, draft.ARC)
        self.assertEqual(draft.refresh(self.fs, settings, scene_time=PEAK).outcome, "unchanged")
        args = ["--scene", str(self.root / "config/earth.toml"), "--project-root",
                str(self.root), "--live"]
        with self.fs.lock(settings.lock), frame_args(args, self.root, PEAK) as (actual, clock, skipped):
            self.assertIs(actual, args)
            self.assertIsNone(clock)
            self.assertFalse(skipped)
        self.assertEqual(self.pair(), (None, b"custom storm arc"))
        (self.root / "config/totalmarker.toml").write_bytes(
            b'[storm]\narc_output="arcs/meteor"\n[meteor_showers]\nenabled=true\n')
        with self.assertRaisesRegex(ConfigError, "must be distinct"):
            load(self.fs, "config/totalmarker.toml")

    def test_busy_totalmarker_lock_drops_only_meteors_and_renders(self):
        original = (b'[layers]\nmarkers=["markers/storm","markers/meteor"]\n'
                    b'arcs=["arcs/meteor","arcs/storm"]\n')
        (self.root / "config").mkdir()
        (self.root / "config/earth.toml").write_bytes(original)
        (self.root / "config/totalmarker.toml").write_bytes(b'[meteor_showers]\nenabled=true\n')
        self.fs.write(draft.MARKER, b"unpublished marker")
        scene = self.root / "config/earth.toml"
        arguments = ["--scene", str(scene), "--project-root", str(self.root)]
        lock = RootFS.lock

        def no_wait(fs, path, **_):
            return lock(fs, path, timeout=0)

        for output in (["--live"], ["--output", "frame.png"]):
            seen = []

            def observe(argv, **_):
                self.assertEqual(argv[-len(output):], output)
                private = Path(argv[2])
                self.assertNotEqual(private, scene)
                layers = tomllib.loads(private.read_text())["layers"]
                self.assertEqual(layers, {"markers": ["markers/storm"], "arcs": ["arcs/storm"]})
                seen.append(private)

            with (self.fs.lock(self.settings.lock), patch.object(RootFS, "lock", no_wait),
                  patch("totalmarker.santa_wallpaper.subprocess.run", side_effect=observe) as native):
                run_frame(arguments + output, "/scratch/test-renderer", self.root, PEAK)
                native.assert_called_once()
            self.assertFalse(seen[0].exists())
        self.assertEqual(scene.read_bytes(), original)
        self.assertEqual(self.pair(), (b"unpublished marker", None))

    def test_live_frame_shares_whole_utc_and_disable_removes_pair(self):
        (self.root / "config").mkdir()
        (self.root / "config/earth.toml").write_bytes(b'[layers]\nmarkers=["markers/meteor"]\narcs=["arcs/meteor"]\n')
        (self.root / "config/totalmarker.toml").write_bytes(b'[meteor_showers]\nenabled=true\n')
        args = ["--scene", str(self.root / "config/earth.toml"), "--project-root",
                str(self.root), "--live"]
        with frame_args(args, self.root, PEAK.replace(microsecond=900000)) as (actual, private_clock, skipped):
            self.assertIsNone(private_clock)
            self.assertFalse(skipped)
            self.assertEqual(actual[-2:], ["--at", "2026-12-14T07:00:00Z"])
            want = render(load_catalog(), PEAK)
            self.assertEqual(self.pair(), (want.markers, want.arcs))
        (self.root / "config/totalmarker.toml").write_bytes(b'[meteor_showers]\nenabled=false\n')
        with frame_args(args, self.root, PEAK) as (actual, private_clock, skipped):
            self.assertIsNone(private_clock)
            self.assertFalse(skipped)
            self.assertEqual(actual[-2:], ["--at", "2026-12-14T07:00:00Z"])
            self.assertEqual(self.pair(), (None, None))

    def test_live_file_output_uses_private_fixed_clock_without_changing_source(self):
        (self.root / "config").mkdir()
        scene = self.root / "config/earth.toml"
        original = b'[layers]\nmarkers=["markers/meteor"]\narcs=["arcs/meteor"]\n'
        scene.write_bytes(original)
        (self.root / "config/totalmarker.toml").write_bytes(b'[meteor_showers]\nenabled=true\n')
        args = ["--scene", str(scene), "--project-root", str(self.root),
                "--output", str(self.root / "test.png")]
        seen = []

        def observed(argv, **_):
            private = Path(argv[2])
            self.assertNotEqual(private, scene)
            self.assertEqual(tomllib.loads(private.read_text())["clock"]["utc"],
                             "2026-12-14T07:00:00Z")
            want = render(load_catalog(), PEAK)
            self.assertEqual(self.pair(), (want.markers, want.arcs))
            seen.append(private)

        with patch("totalmarker.santa_wallpaper.subprocess.run", side_effect=observed):
            run_frame(args, "/scratch/test-renderer", self.root, PEAK)
        self.assertEqual(scene.read_bytes(), original)
        self.assertEqual(len(seen), 1)
        self.assertFalse(seen[0].exists())
