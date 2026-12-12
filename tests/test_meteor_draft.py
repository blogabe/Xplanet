from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from totalmarker.errors import FeedError, StorageError
from totalmarker.features import meteor as draft
from totalmarker.meteor_model import (CATALOG_PATH, DARK, HIGH, IRIS, IRIS_DIM, IRIS_LABEL,
                                      _lat_lon, boundary, dot, earth_vectors, leading_edge,
                                      load_catalog, parse_catalog, render, short_segment, vector)
from totalmarker.paths import RootFS

PEAK = datetime(2026, 12, 14, 7, tzinfo=timezone.utc)


class MeteorGeometryTests(unittest.TestCase):
    def test_catalog_validation_and_activity_boundary(self):
        catalog = load_catalog()
        gem, = catalog.showers
        self.assertEqual((gem.name, gem.ra_deg, gem.dec_deg), ("Geminids", 112, 33))
        self.assertEqual(catalog.active_at(gem.active_from - timedelta(microseconds=1)), ())
        self.assertEqual(catalog.active_at(gem.active_from), (gem,))
        self.assertEqual(catalog.active_at(gem.active_until - timedelta(microseconds=1)), (gem,))
        self.assertEqual(catalog.active_at(gem.active_until), ())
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

    def test_same_utc_renders_same_pair_and_next_frame_moves(self):
        catalog = load_catalog()
        first = render(catalog, PEAK)
        self.assertEqual(first, render(catalog, PEAK.astimezone(timezone(timedelta(hours=-8)))))
        later = render(catalog, PEAK + timedelta(hours=3))
        self.assertNotEqual(first.markers.splitlines()[1], later.markers.splitlines()[1])
        self.assertIn(IRIS_LABEL.encode(), first.markers)
        self.assertIn(IRIS.encode(), first.arcs)
        self.assertIn(IRIS_DIM.encode(), first.arcs)
        self.assertEqual(first.count, 1)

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

    def refresh(self, at=PEAK, enable=True, **kwargs):
        return draft.refresh(self.fs, enabled=enable, scene_time=at, **kwargs)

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
        self.assertEqual(self.refresh(PEAK.replace(day=21)).outcome, "removed")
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
