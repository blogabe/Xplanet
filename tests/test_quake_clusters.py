"""Optional quake clusters: public South Bay replay and publication boundaries."""
from pathlib import Path
import re
import struct

from totalmarker.config import QUAKE_CLUSTER_MARKER
from totalmarker.errors import ConfigError
from totalmarker.features.quake import run
from totalmarker.http import Fetcher, Response
from totalmarker.quake_clusters import find_clusters
from totalmarker.quake_geojson import parse_geojson

from .support import Sandbox, ScriptedTransport
from .test_quake import NOW, feature, feed, response

FIXTURE = Path(__file__).parent / "fixtures/usgs_south_bay_quakes_20261203.geojson"
ON = "[quake]\nclusters_enabled = true\ncheck_interval_minutes = 0\n"


class QuakeClusterTests(Sandbox):
    def test_real_south_bay_without_mainshock(self):
        events, generated = parse_geojson(FIXTURE.read_bytes(), 3)
        events = [event for event in events if event.id != "ci41581136"]
        self.assertLess(max(event.magnitude for event in events), 5)
        groups = find_clusters(events, generated)
        self.assertEqual([(g.anchor.id, g.count) for g in groups], [("ci41581512", 12)])
        self.assertEqual(find_clusters(reversed(events), generated), groups)

    def test_radius_is_from_anchor_and_crosses_dateline(self):
        cases = [feature("a", 4.5, lon=179.96, lat=0),
                 feature("b", 3.0, lon=-179.95, lat=0),
                 feature("c", 3.0, lon=179.86, lat=0),
                 feature("chain", 3.2, lon=-179.85, lat=0),
                 feature("duplicate-cluster-anchor", 4.2, lon=179.95, lat=0)]
        groups = find_clusters(parse_geojson(feed(*cases), 3)[0], NOW)
        self.assertEqual([(g.anchor.id, g.count) for g in groups], [("a", 4)])

    def test_close_groups_show_one_label_without_inflating_counts(self):
        cases = [feature(f"{prefix}{i}", magnitude if not i else 3, lon=lon, lat=0)
                 for prefix, magnitude, lon in (("a", 4.8, 0), ("b", 4.5, .25), ("c", 4.3, .60))
                 for i in range(3)]
        groups = find_clusters(parse_geojson(feed(*cases), 3)[0], NOW)
        self.assertEqual([(g.anchor.id, g.count) for g in groups], [("a0", 3), ("c0", 3)])

    def test_window_and_event_type(self):
        oldest = (NOW - 7 * 86400) * 1000
        cases = [feature("a", 4.5), feature("b", 3, origin=oldest),
                 feature("c", 3, origin=NOW * 1000),
                 feature("too-old", 4, origin=oldest - 1),
                 feature("future", 4, origin=NOW * 1000 + 1),
                 feature("blast", 4)]
        cases[-1]["properties"]["type"] = "quarry blast"
        groups = find_clusters(parse_geojson(feed(*cases), 3)[0], NOW)
        self.assertEqual([g.count for g in groups], [3])
        self.assertEqual(find_clusters(parse_geojson(feed(*cases[1:]), 3)[0], NOW), [])

    def test_incomplete_feed_choices_are_rejected(self):
        for setting in ('reporting_duration = "Day"', 'reporting_size = "4.5"',
                        'reporting_size = "Significant"'):
            with self.subTest(setting=setting), self.assertRaisesRegex(ConfigError, "clusters need"):
                self.toml_config(ON + setting + "\n")
        with self.assertRaisesRegex(ConfigError, "wrong type"):
            self.toml_config('[quake]\nclusters_enabled = "yes"\n')

    def test_refresh_publishes_cluster_then_retains_and_removes_it(self):
        settings = self.toml_config(ON + "minimum_magnitude = 5.0\n")
        def publish(reply, offset):
            return run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(reply)),
                       now=NOW + offset)
        data = feed(feature("a", 4.5), feature("b", 3), feature("c", 3))
        result = publish(response(data, etag='"v1"'), 0)
        self.assertEqual((result.outcome, result.count, result.cluster_count), ("changed", 0, 1))
        marker = self.fs.read(settings.quake.marker)
        cluster = self.fs.read(QUAKE_CLUSTER_MARKER)
        self.assertNotIn(b"quakes", marker)
        self.assertIn(b'"3 quakes"', cluster)
        self.assertEqual(publish(Response(304, {}), 1).cluster_count, 1)
        self.assertEqual(self.fs.read(QUAKE_CLUSTER_MARKER), cluster)
        self.assertEqual(publish(response(b"{}"), 2).outcome, "failed")
        self.assertEqual(self.fs.read(QUAKE_CLUSTER_MARKER), cluster)
        result = publish(response(feed(generated=(NOW + 7 * 86400) * 1000)), 7 * 86400)
        self.assertEqual((result.outcome, result.count, result.cluster_count), ("changed", 0, 0))
        self.assertNotIn(b"3 quakes", self.fs.read(QUAKE_CLUSTER_MARKER))

    def test_style_settings_change_sprite_but_not_regular_quakes(self):
        data = feed(feature("a", 4.5), feature("b", 3), feature("c", 3), feature("solo", 6))
        def refresh(style, offset):
            settings = self.toml_config(ON + style)
            run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(response(data))),
                now=NOW + offset)
            clusters = self.fs.read(QUAKE_CLUSTER_MARKER)
            asset = re.search(rb"image=([^ ]+)", clusters)[1].decode()
            art = self.fs.read("images/" + asset)
            size = struct.unpack(">II", art[16:24])
            return self.fs.read(settings.quake.marker), asset, art, size
        first = refresh('clusters_color = "0x865E50"\nclusters_size_px = 24\n', 0)
        color = refresh('clusters_color = "0x796274"\nclusters_size_px = 24\n', 1)
        large = refresh('clusters_color = "0x796274"\nclusters_size_px = 32\n', 2)
        self.assertEqual(first[0], color[0])
        self.assertEqual(first[0], large[0])
        self.assertEqual(first[3], color[3])
        self.assertNotEqual(first[1:3], color[1:3])
        self.assertGreater(large[3][0], color[3][0])

    def test_missing_sprite_rebuilds_even_within_the_interval(self):
        settings = self.toml_config(ON.replace(" = 0\n", " = 18\n"))
        data = feed(feature("a", 4.5), feature("b", 3), feature("c", 3))
        run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(response(data))), now=NOW)
        layer = self.fs.read(QUAKE_CLUSTER_MARKER)
        image = "images/" + re.search(rb"image=([^ ]+)", layer)[1].decode()
        self.fs.unlink(image)
        run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(response(data))), now=NOW+1)
        self.assertIsNotNone(self.fs.read(image))
        self.assertEqual(self.fs.read(QUAKE_CLUSTER_MARKER), layer)

    def test_disabling_clears_managed_layer_without_touching_last_good_quakes(self):
        settings = self.toml_config(ON)
        data = feed(feature("a", 4.5), feature("b", 3), feature("c", 3), feature("solo", 6))
        run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(response(data))), now=NOW)
        marker = self.fs.read(settings.quake.marker)
        settings = self.toml_config(ON.replace("true","false"))
        result = run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(response(b"{}"))), now=NOW+1)
        self.assertEqual(result.outcome, "failed")
        self.assertEqual(self.fs.read(settings.quake.marker), marker)
        self.assertNotIn(b'"3 quakes"', self.fs.read(QUAKE_CLUSTER_MARKER))

    def test_style_bounds_and_path_ownership(self):
        invalid = ('clusters_size_px = 7', 'clusters_size_px = 65',
                   'clusters_size_px = 24.0', 'clusters_size_px = true',
                   'clusters_color = "red"', 'clusters_color = "0x12345"',
                   'output = "markers/quake-clusters"')
        for setting in invalid:
            with self.subTest(setting=setting), self.assertRaises(ConfigError):
                self.toml_config(ON + setting + "\n")

    def test_off_preserves_previous_bare_marker_behavior(self):
        settings = self.toml_config("[quake]\nminimum_magnitude = 5\n")
        data = feed(feature("a", 4.5), feature("b", 3), feature("c", 3), feature("solo", 6))
        result = run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(response(data))), now=NOW)
        marker = self.fs.read(settings.quake.marker)
        self.assertEqual((result.count, result.cluster_count), (1, None))
        self.assertIn(b'"6.0"', marker)
        self.assertNotIn(b"quakes", marker)
