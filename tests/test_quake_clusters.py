"""Optional quake clusters: synthetic catalog coverage and publication boundaries."""
import re
import struct
from unittest.mock import patch

from totalmarker.config import QUAKE_CLUSTER_MARKER
from totalmarker.errors import ConfigError, StorageError
from totalmarker.features.quake import run
from totalmarker.http import Fetcher, Response
from totalmarker.quake_clusters import find_clusters
from totalmarker.quake_geojson import parse_geojson
from totalmarker.state import json_bytes

from .support import Sandbox, ScriptedTransport
from .test_quake import NOW, feature, feed, response

ON = "[quake]\nclusters_enabled = true\ncheck_interval_minutes = 0\n"


class QuakeClusterTests(Sandbox):
    def test_synthetic_catalog_clusters_without_mainshock(self):
        # Independent synthetic feed. The mainshock is filtered for this
        # case; the nearby M2.95 record must not round up into membership.
        nearby = [feature(f"member-{i}", 3 + i / 10, lon=.01 * i, lat=0,
                          place="Synthetic catalog") for i in range(11)]
        background = [feature(f"background-{i}", 4.1, lon=.6 + i * .25, lat=0,
                              place="Synthetic catalog") for i in range(16)]
        catalog = feed(feature("mainshock", 5.01, lon=0, lat=0, place="Synthetic catalog"),
                       feature("anchor", 4.8, lon=0, lat=0, place="Synthetic catalog"),
                       feature("below-cutoff", 2.95, lon=.02, lat=0, place="Synthetic catalog"),
                       *nearby, *background)
        events, generated = parse_geojson(catalog, 3)
        self.assertEqual(len(events), 29)
        events = [event for event in events if event.id != "mainshock"]
        self.assertLess(max(event.magnitude for event in events), 5)
        groups = find_clusters(events, generated)
        self.assertEqual([(g.anchor.id, g.count) for g in groups], [("anchor", 12)])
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

    def test_cluster_failures_do_not_block_a_new_large_quake(self):
        settings = self.toml_config(ON + "minimum_magnitude = 5.0\n")
        baseline = feed(feature("a", 4.5), feature("b", 3), feature("c", 3))
        run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(response(baseline))), now=NOW)
        before = self.fs.read(QUAKE_CLUSTER_MARKER)
        malformed_small = feature("small", 3.5, lon=181)
        for i, (data, warning) in enumerate((
                (feed(feature("large", 7.2), malformed_small), "longitude"),
                (feed(feature("large", 7.3), feature("anchor", 4.5),
                      *(feature(f"small-{i}", 3.1) for i in range(1024))), "drawing size")), 2):
            with self.subTest(warning=warning):
                result = run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(response(data))),
                             now=NOW + i)
                self.assertEqual((result.outcome, result.count, result.successful_at),
                                 ("changed", 1, NOW + i))
                self.assertIn(warning, result.cluster_warning)
                self.assertIn(f'"7.{i}"'.encode(), self.fs.read(settings.quake.marker))
                self.assertEqual(self.fs.read(QUAKE_CLUSTER_MARKER), before)
                self.assertEqual(result.cluster_count, 1)
        record = self.read_state(settings)["products"]["quake"]
        self.assertTrue(record["cluster_pending"])
        self.assertIn("drawing size", record["cluster_warning"])
        self.assertNotIn("last_error", record)
        self.assertIn(b'"cluster_warning"', self.fs.read(settings.log))

    def test_an_independently_stale_cluster_layer_does_not_outlive_the_healthy_quake_feed(self):
        settings = self.toml_config(ON + "minimum_magnitude = 5.0\n")
        data = feed(feature("a", 4.5), feature("b", 3), feature("c", 3))
        run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(response(data))), now=NOW)
        self.assertIn(b"3 quakes", self.fs.read(QUAKE_CLUSTER_MARKER))
        late = NOW + 2 * settings.quake.warning + 1
        broken_optional = feed(feature("large", 7.2), feature("small", 3.5, lon=181),
                               generated=late * 1000)
        result = run(self.fs, settings,
                     fetcher=Fetcher(ScriptedTransport(response(broken_optional))), now=late)
        self.assertEqual((result.outcome, result.count, result.cluster_count), ("changed", 1, 0))
        self.assertIn(b'"7.2"', self.fs.read(settings.quake.marker))
        self.assertNotIn(b"3 quakes", self.fs.read(QUAKE_CLUSTER_MARKER))

    def test_unmanaged_cluster_file_does_not_block_fetch_or_quake_publish(self):
        settings = self.toml_config(ON)
        unmanaged = b"# My own marker\n"
        self.fs.write(QUAKE_CLUSTER_MARKER, unmanaged)
        transport = ScriptedTransport(response(feed(feature(mag=7.1))))
        result = run(self.fs, settings, fetcher=Fetcher(transport), now=NOW)
        self.assertEqual(result.outcome, "changed")
        self.assertIn("unmanaged", result.cluster_warning)
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(self.fs.read(QUAKE_CLUSTER_MARKER), unmanaged)
        self.assertIn(b'"7.1"', self.fs.read(settings.quake.marker))

    def test_bad_validators_leave_both_marker_files_and_sprites_unchanged(self):
        settings = self.toml_config(ON)
        small = (feature("a", 4.5), feature("b", 3), feature("c", 3))
        first = response(feed(*small, feature("large", 7.1)), etag='"valid"')
        run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(first)), now=NOW)
        before = (self.fs.read(settings.quake.marker), self.fs.read(QUAKE_CLUSTER_MARKER))
        assets = self.fs.root / "images/totalmarker-quake-clusters"
        sprite_set = set(assets.iterdir())
        bad = response(feed(*small, feature("new", 3.4), feature("large", 7.2)),
                       etag="bad\nvalue")
        result = run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(bad)), now=NOW+1)
        self.assertEqual(result.outcome, "failed")
        self.assertIn("invalid HTTP validator", result.message)
        self.assertEqual((self.fs.read(settings.quake.marker), self.fs.read(QUAKE_CLUSTER_MARKER)),
                         before)
        self.assertEqual(set(assets.iterdir()), sprite_set)

    def test_incomplete_optional_publication_forces_unconditional_recovery(self):
        settings = self.toml_config(ON.replace(" = 0\n", " = 18\n"))
        data = feed(feature("a", 4.5), feature("b", 3), feature("c", 3))
        run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(response(data, etag='"v1"'))),
            now=NOW)
        state = self.read_state(settings)
        state["products"]["quake"]["cluster_pending"] = True
        self.fs.write(settings.state, json_bytes(state))
        transport = ScriptedTransport(response(data, etag='"v1"'))
        result = run(self.fs, settings, fetcher=Fetcher(transport), now=NOW+1)
        self.assertEqual(result.outcome, "unchanged")
        self.assertNotIn("If-None-Match", transport.calls[0][1])
        self.assertNotIn("cluster_pending", self.read_state(settings)["products"]["quake"])

    def test_prunes_retired_managed_sprites_but_keeps_current_and_unknown_files(self):
        settings = self.toml_config(ON)
        assets = self.fs.root / "images/totalmarker-quake-clusters"
        paths = []
        for i, count in enumerate((3, 4, 5)):
            data = feed(feature("a", 4.5), *(feature(f"q{n}", 3) for n in range(count-1)))
            result = run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(response(data))),
                         now=NOW+i)
            self.assertEqual(result.outcome, "changed")
            layer = self.fs.read(QUAKE_CLUSTER_MARKER)
            paths.append(self.fs.root / "images" / re.search(rb"image=([^ ]+)", layer)[1].decode())
            if i == 0:
                unknown = assets / ("f" * 64 + ".png")
                unknown.write_bytes(b"personal data")
            self.assertTrue(paths[i].is_file())
            if i >= 1:
                self.assertTrue(paths[i-1].is_file())
        self.assertFalse(paths[0].exists())
        self.assertEqual(unknown.read_bytes(), b"personal data")

    def test_not_modified_can_prune_a_retired_sprite(self):
        settings = self.toml_config(ON)
        small = (feature("a", 4.5), feature("b", 3), feature("c", 3))
        def publish(reply, offset):
            return run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(reply)), now=NOW+offset)

        def sprite():
            layer = self.fs.read(QUAKE_CLUSTER_MARKER)
            return "images/" + re.search(rb"image=([^ ]+)", layer)[1].decode()

        publish(response(feed(*small)), 0)
        old = sprite()
        publish(response(feed(*small, feature("d", 3)), etag='"v2"'), 1)
        active = sprite()
        self.assertIsNotNone(self.fs.read(old))
        result = publish(Response(304, {}), 2)
        self.assertEqual(result.outcome, "unchanged")
        self.assertIsNone(self.fs.read(old))
        self.assertIsNotNone(self.fs.read(active))
        self.assertNotIn("cluster_retired_assets", self.read_state(settings)["products"]["quake"])

    def test_optional_marker_write_failure_leaves_valid_ordinary_result(self):
        settings = self.toml_config(ON)
        small = (feature("a", 4.5), feature("b", 3), feature("c", 3))
        run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(response(feed(*small)))), now=NOW)
        before = self.fs.read(QUAKE_CLUSTER_MARKER)
        assets = self.fs.root / "images/totalmarker-quake-clusters"
        old_assets = set(assets.iterdir())
        write = self.fs.write

        def write_with_cluster_failure(path, data, **kwargs):
            if path == QUAKE_CLUSTER_MARKER:
                raise StorageError("Cannot publish the optional marker")
            return write(path, data, **kwargs)

        data = feed(*small, feature("d", 3), feature("large", 7.1))
        with patch.object(self.fs, "write", side_effect=write_with_cluster_failure):
            result = run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(response(data))),
                         now=NOW+1)
        self.assertEqual((result.outcome, result.count), ("changed", 1))
        self.assertIn("Cannot publish", result.cluster_warning)
        self.assertIn(b'"7.1"', self.fs.read(settings.quake.marker))
        self.assertEqual(self.fs.read(QUAKE_CLUSTER_MARKER), before)
        self.assertEqual(set(assets.iterdir()), old_assets)
