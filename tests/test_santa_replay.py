"""Offline Santa replay, with one clock for the trail, marker, and render."""
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta, timezone
import io
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from totalmarker import santa_replay as santa


START, END = santa.season_window(2026)


class SantaReplayTests(unittest.TestCase):
    def setUp(self):
        self.route = santa.read_route(santa.PROJECT / santa.ROUTE)

    def test_same_offline_route_recurs_at_the_utc_boundaries(self):
        second = timedelta(seconds=1)
        for year in (2026, 2027, 2028):
            with self.subTest(year=year):
                start = datetime(year, 12, 24, 10, tzinfo=UTC)
                end = datetime(year, 12, 25, 10, tzinfo=UTC)
                self.assertIsNone(santa.frame_at(start - second, self.route))
                self.assertIsNone(santa.frame_at(end, self.route))
                for delta in (timedelta(), timedelta(hours=5), end - start - second):
                    self.assertEqual(santa.frame_at(start + delta, self.route),
                                     santa.frame_at(START + delta, self.route))

    def test_utc_window_when_the_local_calendar_is_a_day_ahead(self):
        pacific = timezone(timedelta(hours=-8))
        farther_east = timezone(timedelta(hours=14))
        for year in (2026, 2027):
            with self.subTest(year=year):
                start = datetime(year, 12, 24, 10, tzinfo=UTC)
                end = datetime(year, 12, 25, 10, tzinfo=UTC)
                self.assertEqual(start.astimezone(farther_east).day, 25)
                self.assertEqual(start.astimezone(pacific).day, 24)
                for zone in (pacific, farther_east):
                    before = (start - timedelta(seconds=1)).astimezone(zone)
                    self.assertIsNone(santa.frame_at(before, self.route))
                    self.assertEqual(santa.frame_at(start.astimezone(zone), self.route),
                                     santa.frame_at(start, self.route))
                    self.assertIsNone(santa.frame_at(end.astimezone(zone), self.route))
        local_new_year = datetime(2028, 1, 1, tzinfo=farther_east)
        with patch.object(santa, "season_window", wraps=santa.season_window) as choose:
            self.assertIsNone(santa.frame_at(local_new_year, self.route))
        choose.assert_called_once_with(2027)

    def test_half_open_window_and_fixed_offsets(self):
        second = timedelta(seconds=1)
        self.assertIsNone(santa.frame_at(START - second, self.route))
        first = santa.frame_at(START, self.route)
        self.assertEqual(first.head, self.route[0].place)
        self.assertEqual(first.trail, ())
        last = santa.frame_at(END - second, self.route)
        self.assertNotEqual(last.head, first.head)
        self.assertTrue(last.trail)
        self.assertIsNone(santa.frame_at(END, self.route))
        at = START + timedelta(hours=9)
        for offset in (-8, 0, 14):
            self.assertEqual(santa.frame_at(at, self.route), santa.frame_at(
                at.astimezone(timezone(timedelta(hours=offset))), self.route))
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            santa.frame_at(at.replace(tzinfo=None), self.route)

    def test_seam_has_no_world_spanning_segment(self):
        a, b = santa.Place(0, 179), santa.Place(2, -179)
        self.assertEqual(santa.interpolate(a, b, 0.5), santa.Place(1, -180))
        self.assertEqual(santa.seam_segments(a, b), (
            (a, santa.Place(1, 180)), (santa.Place(1, -180), b)))
        self.assertEqual(santa.seam_segments(b, a), (
            (b, santa.Place(1, -180)), (santa.Place(1, 180), a)))
        at = START + timedelta(seconds=400)
        past_seam = santa.frame_at(at, self.route)
        self.assertTrue(past_seam.trail)
        self.assertTrue(all(abs(a.lon - b.lon) < 180 for a, b in past_seam.trail))
        self.assertEqual(past_seam.trail[-1][-1], past_seam.head)

    def test_archived_order_stop_timings_and_palette(self):
        self.assertEqual(len(self.route), 420)
        self.assertEqual(self.route[-1].elapsed, 90000)
        self.assertEqual(self.route[0].place, self.route[-1].place)
        stop = self.route[1]
        self.assertEqual((stop.elapsed, stop.departure), (540, 600))
        for source_second in (541, 599):
            at = START + timedelta(seconds=source_second * 24 / 25)
            self.assertEqual(santa.frame_at(at, self.route).head, stop.place)
        final = santa.frame_at(END - timedelta(seconds=1), self.route)
        self.assertEqual(set(final.trail_phases), {0, 1, 2, 3})
        self.assertEqual(len(final.trail), len(final.trail_phases))

    def test_scene_lists_fixed_files_and_no_future_trail(self):
        snapshots = []
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            for seconds in (0, 100):
                instant = START + timedelta(seconds=seconds)
                path = santa.scene_at(project, instant, santa.frame_at(instant, self.route))
                doc = tomllib.loads(path.read_text())
                snapshots.append(doc)
                marker = (project / "santa-marker.txt").read_text()
                trail = (project / "santa-trail.txt").read_text()
                self.assertEqual(len(marker.splitlines()), 1)
                self.assertIn('"Santa"', marker)
                self.assertIn(" fontrole=accent", marker)
                self.assertNotIn(" fontsize=", marker)
                self.assertEqual(bool(trail.splitlines()), seconds > 0)
                if seconds:
                    self.assertEqual(trail.splitlines()[-1].split()[2:4], marker.split()[:2])
            self.assertEqual(snapshots[0]["layers"], snapshots[1]["layers"])

    def test_off_by_invocation_outside_window_does_not_write(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            output = Path(tmp) / "new"
            args = dict(assets=Path(tmp), renderer=Path(tmp) / "missing", watch=False)
            with patch.object(santa, "render") as render:
                self.assertEqual(santa.replay(output, now=lambda: START - timedelta(days=1),
                                              **args), 0)
                self.assertEqual(santa.replay(output, now=lambda: END, **args), 0)
            render.assert_not_called()
            self.assertFalse(output.exists())

    def test_watch_waits_and_cleans_up_without_rewriting_other_files(self):
        start, end = santa.season_window(2027)
        now = start - timedelta(seconds=5)
        output_states = []
        frames = []
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            root = Path(tmp)
            unrelated = root / "wallpaper.png"
            unrelated.write_bytes(b"untouched")
            target = root / "new"
            def sleep(seconds):
                nonlocal now
                output_states.append((seconds, (target / "santa-replay.png").exists()))
                now = start if now < start else end
            def render(renderer, project, output, instant, frame):
                frames.append(instant)
                output.write_bytes(b"fake PNG")
            with patch.object(santa, "render", side_effect=render), patch.object(santa, "prepare"):
                self.assertEqual(santa.replay(
                    target, now=lambda: now, sleep=sleep,
                    assets=santa.PROJECT, renderer=Path("xplanet2"), watch=True), 0)
            self.assertEqual(frames, [start])
            self.assertEqual(output_states, [(5, False), (60, True)])
            self.assertEqual(list(target.iterdir()), [])
            self.assertEqual(unrelated.read_bytes(), b"untouched")

    def test_does_not_take_over_an_existing_output_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            file = root / "santa-replay.png"
            file.write_bytes(b"not ours")
            with self.assertRaises(FileExistsError):
                santa.replay(root, now=lambda: START, assets=santa.PROJECT,
                             renderer=Path("xplanet2"), watch=True)
            self.assertEqual(file.read_bytes(), b"not ours")
