import unittest

from configurator.replay import ReplayRange, timeline_time


class ReplayRangeTests(unittest.TestCase):
    def test_grid_includes_start_and_only_aligned_final_frame(self):
        spec = ReplayRange.parse("2026-12-06T23:59:00Z", "2026-12-07T00:01:01Z", "60")
        self.assertEqual(spec.count, 3)
        self.assertEqual(spec.frame(1), "2026-12-06T23:59:00Z")
        self.assertEqual(spec.frame(3), "2026-12-07T00:01:00Z")
        for number in (0, 4):
            with self.assertRaises(ValueError):
                spec.frame(number)

    def test_bounds_and_invalid_input(self):
        for start, end, step in (
            ("1899-12-31T00:00:00Z", "1900-01-01T00:00:00Z", "60"),
            ("2026-12-06T00:00:00Z", "2026-12-07T00:00:00Z", "1"),
            ("2026-12-07T00:00:00Z", "2026-12-06T00:00:00Z", "60"),
            ("2026-12-06T00:00:60Z", "2026-12-07T00:00:00Z", "60"),
            ("2026-12-06T00:00:00Z", "2026-12-07T00:00:00Z", "0"),
            ("2026-12-06T00:00:00Z", "2026-12-07T00:00:00Z", "4294967296"),
        ):
            with self.subTest(start=start, end=end, step=step), self.assertRaises(ValueError):
                ReplayRange.parse(start, end, step)
        self.assertEqual(timeline_time("9999-12-31T23:59:59Z").year, 9999)
