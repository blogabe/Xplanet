"""Offline USGS GeoJSON and quake publication contracts."""
from dataclasses import asdict, replace
import hashlib
import json
from pathlib import Path

from totalmarker.config import QuakeOptions
from totalmarker.errors import FeedError, StorageError
from totalmarker.features.quake import run
from totalmarker.http import Fetcher, Response
from totalmarker.labels import legacy_time
from totalmarker.quake_geojson import parse_geojson, render_body
from totalmarker.state import MarkerPublisher, json_bytes, load_state, recover_pending
from .support import Sandbox, ScriptedTransport

NOW = 1_700_000_000
SAMPLE = (Path(__file__).parent / "fixtures/usgs_quake_selected_20261019.geojson").read_bytes()


def feature(ident="us1", mag=6.0, lon=-155.3, lat=19.4, depth=12.5,
            origin=1_699_990_000_000, updated=1_699_995_000_000, place="Hawaiʻi"):
    return {"type": "Feature", "id": ident,
            "geometry": {"type": "Point", "coordinates": [lon, lat, depth]},
            "properties": {"mag": mag, "time": origin, "updated": updated,
                           "place": place, "type": "earthquake"}}


def feed(*features, generated=1_699_999_970_000):
    return json.dumps({"type": "FeatureCollection",
                       "metadata": {"generated": generated, "count": len(features)},
                       "features": list(features)}).encode()


def response(body, **headers):
    return Response(200, {"content-type": "application/geo+json", **headers}, body)


class QuakeTests(Sandbox):
    def run_with(self, settings, *responses, now=NOW):
        transport = ScriptedTransport(*responses)
        result = run(self.fs, settings, fetcher=Fetcher(transport), now=now)
        return result, transport

    def test_unmatched_304_fails_without_inventing_output(self):
        settings = self.toml_config()
        result, transport = self.run_with(settings, Response(304, {}))
        self.assertEqual(result.outcome, "failed")
        self.assertEqual(len(transport.calls), 1)
        self.assertIsNone(self.fs.read("markers/quake"))
        record = load_state(self.fs, settings.state)["products"]["quake"]
        self.assertEqual(record["last_outcome"], "failed")
        self.assertNotIn("successful_at", record)

    def test_invalid_saved_validator_refuses_before_fetch_and_preserves_output(self):
        settings = self.toml_config("[quake]\ncheck_interval_minutes = 0\n")
        self.run_with(settings, response(feed(feature()), etag='"good"'))
        original = self.fs.read(settings.quake.marker)
        state = load_state(self.fs, settings.state)
        state["products"]["quake"]["etag"] = "invalid\r\nheader"
        self.fs.write(settings.state, json_bytes(state))
        transport = ScriptedTransport()
        with self.assertRaises(StorageError):
            run(self.fs, settings, fetcher=Fetcher(transport), now=NOW + 1)
        self.assertEqual(transport.calls, [])
        self.assertEqual(self.fs.read(settings.quake.marker), original)
        self.assertFalse(self.fs.file_stat(settings.quake.journal))

    def test_config_selects_all_duration_and_size_feeds(self):
        settings = self.toml_config()
        self.assertEqual(settings.quake.url,
                         "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_week.geojson")
        self.assertEqual(settings.quake.minimum, 6)
        self.assertEqual(settings.quake.warning, 10800)
        for duration in ("Day", "Week", "Month"):
            for size in ("All", "1.0", "2.5", "4.5", "Significant"):
                selected = self.toml_config(f'[quake]\nreporting_duration = "{duration}"\n'
                                            f'reporting_size = "{size}"\n')
                self.assertTrue(selected.quake.url.endswith(
                    f"{size.lower()}_{duration.lower()}.geojson"))

    def test_official_selected_snapshot_fixture(self):
        events, generated = parse_geojson(SAMPLE, 6)
        self.assertEqual(generated, 1_792_381_805)
        self.assertEqual([event.id for event in events],
                         ["us6000u2mq", "us6000u24c", "us6000u214",
                          "us6000u1z5", "us6000u1wn"])
        self.assertEqual(len(render_body(events, QuakeOptions()).splitlines()), 10)

    def test_parser_accepts_nullable_optional_fields_and_correct_coordinate_order(self):
        f = feature(depth=None, updated=None, place=None)
        f["properties"]["magType"] = None
        events, generated = parse_geojson(feed(f, feature("small", 5.9)), 6)
        self.assertEqual(len(events), 1)
        self.assertEqual((events[0].lat, events[0].lon, events[0].depth),
                         (19.4, -155.3, None))
        self.assertIsNone(events[0].revised_at)
        self.assertEqual(generated, 1_699_999_970)
        self.assertIn('"6.0" color=Yellow align=Above',
                      render_body(events, QuakeOptions()).decode())

    def test_oversized_provider_label_keeps_last_good_and_success_time(self):
        settings = self.toml_config('[quake]\ncheck_interval_minutes = 0\ndetail = "<location>"\n')
        self.run_with(settings, response(feed(feature())))
        before = self.fs.read(settings.quake.marker)
        result, _ = self.run_with(settings, response(feed(feature(place="界" * 200), feature("later"))),
                                  now=NOW + 1)
        self.assertEqual(result.outcome, "failed")
        self.assertIn("510-byte limit", result.message)
        self.assertEqual(self.fs.read(settings.quake.marker), before)
        self.assertEqual(result.successful_at, NOW)
        self.assertIn("510-byte limit", self.read_state(settings)["products"]["quake"]["last_error"]["message"])

    def test_previous_parser_identity_forces_unconditional_revalidation(self):
        settings = self.toml_config("[quake]\ncheck_interval_minutes = 60\n")
        self.run_with(settings, response(feed(feature()), etag='"old"'))
        state = self.read_state(settings)
        style = asdict(settings.quake)
        for name in ("journal", "interval", "timeout", "max_bytes", "warning"):
            style.pop(name)
        style["marker"] = str(self.fs.resolve(settings.quake.marker, write=True).relative_to(self.fs.root))
        style["parser_version"] = 1
        old_key = hashlib.sha256(json.dumps(style, sort_keys=True).encode()).hexdigest()
        state["products"]["quake"]["source_key"] = old_key
        self.fs.write(settings.state, json_bytes(state))
        result, transport = self.run_with(settings, response(feed(feature())), now=NOW + 1)
        self.assertEqual(result.outcome, "unchanged")
        self.assertEqual(len(transport.calls), 1)
        self.assertNotIn("If-None-Match", transport.calls[0][1])
        self.assertNotEqual(self.read_state(settings)["products"]["quake"]["source_key"], old_key)

    def test_visible_marker_styling_and_origin_detail(self):
        options = replace(QuakeOptions(), detail="<date> <time> <location> <depth>",
                          pixel_min=4, pixel_max=20, detail_color="Blue",
                          image="icons/quake.png", image_transparent="{30,60,90}")
        event = parse_geojson(feed(feature()), 6)[0][0]
        text = render_body([event], options).decode()
        self.assertIn('image=icons/quake.png color=Salmon transparent={30,60,90}', text)
        self.assertIn('2023-11-14 19:26:40 Hawaiʻi   12.5', text)
        self.assertIn('color=Blue align=Above', text)
        self.assertIn('symbolsize=13.6',
                      render_body([event], replace(options, image="")).decode())

    def test_ordinary_quake_radius_stays_within_renderer_symbol_bounds(self):
        event = parse_geojson(feed(feature()), 6)[0][0]
        for settings, size in (({"pixel_factor": 2}, 248),
                               ({"pixel_factor": 100}, 1024),
                               ({"pixel_max": 2000}, 1024),
                               ({"pixel_factor": 1e-9}, 0)):
            with self.subTest(settings=settings):
                options = replace(QuakeOptions(), **settings)
                text = render_body([event], options).decode().splitlines()[0]
                self.assertTrue(text.endswith(f" symbolsize={size}"), text)

    def test_bad_feed_does_not_become_empty_success(self):
        for raw in [b"", b"{}", b'{"type":"FeatureCollection","features":[]}',
                    feed(feature()).replace(b'"count": 1', b'"count": 2'),
                    feed(feature(lat=91)), feed(feature(origin=None)),
                    feed(feature()).replace(b'"mag": 6.0', b'"mag": NaN')]:
            with self.subTest(raw=raw[:50]), self.assertRaises(FeedError):
                parse_geojson(raw, 6)
        self.assertEqual(parse_geojson(feed(feature(mag=None)), 6)[0], [])

    def test_huge_numeric_field_is_a_feed_failure(self):
        with self.assertRaisesRegex(FeedError, "magnitude"):
            parse_geojson(feed(feature(mag=10 ** 400)), 6)

    def test_huge_number_retains_last_good_and_ages_label(self):
        settings = self.toml_config("[quake]\ncheck_interval_minutes = 0\n")
        first, _ = self.run_with(settings, response(feed(feature())))
        self.assertEqual(first.outcome, "changed")
        marker = self.fs.read(settings.quake.marker)
        later = NOW + 600
        failed, _ = self.run_with(settings,
                                  response(feed(feature(mag=10 ** 400))), now=later)
        self.assertEqual(failed.outcome, "failed")
        self.assertEqual(failed.successful_at, NOW)
        self.assertEqual(self.fs.read(settings.quake.marker), marker)
        row = next(line for line in self.fs.read(settings.labels).decode().splitlines()
                   if "Earthquake Information" in line)
        self.assertIn(legacy_time(NOW), row)
        self.assertIn("color=Red", row)
        self.assertEqual(self.read_state(settings)["products"]["quake"]["last_outcome"],
                         "failed")
        self.assertIn(b'"outcome": "failed"', self.fs.read(settings.log))

    def test_publish_revision_age_out_failure_and_valid_empty(self):
        settings = self.toml_config("[quake]\ncheck_interval_minutes = 0\n")
        old = '-53 -12 "Cloud Map Last Updated UNKNOWN" color=Red image=none position=pixel\n'
        self.fs.write(settings.labels, old.encode())
        first, _ = self.run_with(settings, response(feed(feature()), etag='"a"'))
        self.assertEqual((first.outcome, first.count), ("changed", 1))
        marker1 = self.fs.read(settings.quake.marker)
        label1 = self.fs.read(settings.labels).decode()
        self.assertTrue(label1.startswith(old))
        self.assertIn(f'-68 -13 "Earthquake Information Last Updated {legacy_time(NOW)}"',
                      label1)
        record = self.read_state(settings)["products"]["quake"]
        self.assertEqual((record["latest_origin_at"], record["latest_revision_at"],
                          record["feed_generated_at"], record["fetched_at"],
                          record["installed_at"], record["successful_at"]),
                         (1_699_990_000, 1_699_995_000, 1_699_999_970, NOW, NOW, NOW))
        revised = feature(updated=1_699_998_000_000)
        same, _ = self.run_with(settings, response(feed(
            revised, generated=(NOW + 570) * 1000)), now=NOW + 600)
        self.assertEqual(same.outcome, "unchanged")
        self.assertEqual(self.fs.read(settings.quake.marker), marker1)
        self.assertEqual(same.installed_at, NOW)
        self.assertEqual(same.successful_at, NOW + 600)
        self.assertIn(legacy_time(NOW + 600), self.fs.read(settings.labels).decode())
        changed, _ = self.run_with(settings, response(feed(
            feature(mag=6.4, updated=1_699_999_500_000), generated=(NOW + 1190) * 1000)), now=NOW + 1200)
        self.assertEqual(changed.outcome, "changed")
        self.assertIn('"6.4"', self.fs.read(settings.quake.marker).decode())
        marker2 = self.fs.read(settings.quake.marker)
        failed, _ = self.run_with(settings, response(b"bad"), now=NOW + 1300)
        self.assertEqual(failed.outcome, "failed")
        self.assertEqual(failed.successful_at, NOW + 1200)
        self.assertEqual(self.fs.read(settings.quake.marker), marker2)
        self.assertIn(legacy_time(NOW + 1200), self.fs.read(settings.labels).decode())
        empty, _ = self.run_with(settings, response(feed(generated=(NOW + 1400) * 1000)), now=NOW + 1400)
        self.assertEqual((empty.outcome, empty.count), ("changed", 0))
        self.assertNotIn('symbolsize=', self.fs.read(settings.quake.marker).decode())
        self.assertIn(legacy_time(NOW + 1400), self.fs.read(settings.labels).decode())

    def test_failed_initial_fetch_creates_no_success_label(self):
        settings = self.toml_config("[quake]\ncheck_interval_minutes = 0\n")
        result, _ = self.run_with(settings, response(b"broken"))
        self.assertEqual(result.outcome, "failed")
        self.assertIsNone(self.fs.read(settings.quake.marker))
        self.assertIsNone(self.fs.read(settings.labels))

    def test_feed_304_uses_last_good(self):
        settings = self.toml_config("[quake]\ncheck_interval_minutes = 0\n")
        self.run_with(settings, response(feed(feature()), etag='"v1"'))
        before = self.fs.read(settings.quake.marker)
        result, transport = self.run_with(settings, Response(304, {}), now=NOW + 60)
        self.assertEqual(result.outcome, "unchanged")
        self.assertEqual(transport.calls[0][1]["If-None-Match"], '"v1"')
        self.assertEqual(self.fs.read(settings.quake.marker), before)
        self.assertEqual((result.installed_at, result.successful_at), (NOW, NOW + 60))
        self.assertIn(legacy_time(NOW + 60), self.fs.read(settings.labels).decode())

    def test_cache_hit_refreshes_successful_time_without_fetching(self):
        settings = self.toml_config("[quake]\ncheck_interval_minutes = 60\n")
        self.run_with(settings, response(feed(feature())))
        before = self.fs.read(settings.quake.marker)
        result, transport = self.run_with(settings, now=NOW + 60)
        self.assertEqual(result.outcome, "unchanged")
        self.assertEqual(transport.calls, [])
        self.assertEqual((result.installed_at, result.successful_at), (NOW, NOW + 60))
        self.assertEqual(self.fs.read(settings.quake.marker), before)
        self.assertIn(legacy_time(NOW + 60), self.fs.read(settings.labels).decode())

    def test_source_selection_change_with_same_rendered_set_refreshes_execution_time(self):
        first = self.toml_config("[quake]\ncheck_interval_minutes = 0\n")
        self.run_with(first, response(feed(feature())))
        before = self.fs.read(first.quake.marker)
        second = self.toml_config('[quake]\ncheck_interval_minutes = 0\nreporting_size = "2.5"\n')
        result, transport = self.run_with(second, response(feed(feature())), now=NOW + 60)
        self.assertEqual(result.outcome, "unchanged")
        self.assertEqual(self.fs.read(second.quake.marker), before)
        self.assertEqual(self.read_state(second)["products"]["quake"]["installed_at"], NOW)
        self.assertEqual(result.successful_at, NOW + 60)
        self.assertTrue(transport.calls[0][0].endswith("2.5_week.geojson"))

    def test_generation_controls_publish_cache_reuse_and_expiry(self):
        settings = self.toml_config("[quake]\ncheck_interval_minutes = 20\n")
        for generated in ((NOW - 400 * 86400) * 1000, (NOW + 61) * 1000, None):
            result, _ = self.run_with(settings, response(feed(feature(), generated=generated)))
            self.assertEqual(result.outcome, "failed")
            self.assertIn("generation time", result.message)
            self.assertIsNone(self.fs.read(settings.quake.marker))
            self.assertIsNone(self.fs.read(settings.labels))
        # A report generated 60 seconds ahead is within allowed clock skew.
        first, _ = self.run_with(settings, response(
            feed(feature(), generated=(NOW + 60) * 1000), etag='"v1"'))
        self.assertEqual(first.outcome, "changed")
        before = self.fs.read(settings.quake.marker)
        # Matching files and ETag do not make this a valid 304 after expiry.
        rejected, transport = self.run_with(settings, Response(304, {}), now=NOW + 2461)
        self.assertEqual((rejected.outcome, rejected.successful_at), ("failed", NOW))
        self.assertNotIn("If-None-Match", transport.calls[0][1])
        self.assertEqual(self.fs.read(settings.quake.marker), before)
        self.assertIn("color=Red", self.fs.read(settings.labels).decode())
        later = NOW + 60 + 2 * settings.quake.warning + 1
        withdrawn, _ = self.run_with(settings, response(b"bad"), now=later)
        self.assertEqual((withdrawn.outcome, withdrawn.successful_at), ("failed", NOW))
        self.assertIn("expired quake markers withdrawn", withdrawn.message)
        self.assertNotIn(b"symbolsize=", self.fs.read(settings.quake.marker))
        recovered, _ = self.run_with(settings, response(
            feed(feature(), generated=(later + 1) * 1000)), now=later + 1)
        self.assertEqual(recovered.outcome, "changed")
        self.assertIn(b"symbolsize=", self.fs.read(settings.quake.marker))
        self.assertIn("color=Green", self.fs.read(settings.labels).decode())

    def test_pending_quake_marker_recovery_finishes_state_and_label(self):
        settings = self.toml_config()
        self.run_with(settings, response(feed(feature())))
        state = load_state(self.fs, settings.state)
        state["products"]["quake"]["installed_at"] = NOW + 1
        marker = self.fs.read(settings.quake.marker) + b"# recovered\n"
        digest = hashlib.sha256(marker).hexdigest()
        state["products"]["quake"]["marker_sha256"] = digest
        self.fs.write(settings.quake.marker, marker)
        publisher = MarkerPublisher(self.fs, settings, "quake")
        self.fs.write(settings.quake.journal, json_bytes({
            "schema": 1, "paths": publisher.paths(), "state": state,
            "label": '-53 -13 "Earthquake recovered" color=Green\n',
            "digest": digest}))
        recover_pending(self.fs, settings)
        self.assertEqual(load_state(self.fs, settings.state)["products"]["quake"]["installed_at"],
                         NOW + 1)
        self.assertIn(b"Earthquake recovered", self.fs.read(settings.labels))
        self.assertIsNone(self.fs.read(settings.quake.journal))
