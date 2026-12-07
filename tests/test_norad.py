"""Offline NORAD format fixture: installed Xplanet satellites/README ISS 3LE."""
from datetime import datetime, timedelta, timezone
from contextlib import redirect_stdout
from io import StringIO
import json
import hashlib
from pathlib import Path
from unittest.mock import patch

from totalmarker.errors import ConfigError, DownloadError, FeedError, StorageError
from totalmarker.features.norad import _renderer_supports_alpha5, parse_group, parse_tle, run
from totalmarker.features.norad_omm import catalog_field, omm_to_tle
from totalmarker.http import Fetcher, Response
from totalmarker.health import saved_norad_freshness
from totalmarker.state import json_bytes
from .support import Sandbox, ScriptedTransport


# The published example is copied here so the test remains portable.
SAMPLE = (
    b"ISS (ZARYA)             \n"
    b"1 25544U 98067A   01286.44085648  .00059265  00000-0  81723-3 0  5959\n"
    b"2 25544  51.6394 213.7002 0007838 194.2620 314.2054 15.56596996165535\n"
)
EPOCH = (datetime(2001, 1, 1, tzinfo=timezone.utc)
         + timedelta(days=286.44085648 - 1)).timestamp()
STATIONS = (Path(__file__).parent / "fixtures/norad/stations-selected.synthetic.json").read_bytes()
# Synthetic group discovery with a matching ID outside Xplanet's 5-digit
# TLE representation. The other row is intentionally not a SOYUZ match.
STATIONS_WITH_UNSUPPORTED_SOYUZ = (
    b'[{"OBJECT_NAME":"ISS (ZARYA)","NORAD_CAT_ID":25544},'
    b'{"OBJECT_NAME":"SOYUZ MS-TEST","NORAD_CAT_ID":100057}]'
)


def sample_for(catalog_id, name):
    lines = SAMPLE.decode("ascii").splitlines()
    lines[0] = name
    for index in (1, 2):
        body = lines[index][:2] + f"{catalog_id:05}" + lines[index][7:68]
        lines[index] = body + str(sum(int(char) if char.isdigit() else char == "-"
                                      for char in body) % 10)
    return ("\n".join(lines) + "\n").encode("ascii")


# Published ISS example above represented in OMM units, with a synthetic
# six-digit identity. This is not a captured Soyuz orbital element set.
OMM = {
    "OBJECT_NAME": "SOYUZ MS-TEST", "NORAD_CAT_ID": 100057,
    "OBJECT_ID": "1998-067A", "EPOCH": "2001-10-13T10:34:49.999872",
    "MEAN_MOTION": 15.56596996, "ECCENTRICITY": 0.0007838,
    "INCLINATION": 51.6394, "RA_OF_ASC_NODE": 213.7002,
    "ARG_OF_PERICENTER": 194.2620, "MEAN_ANOMALY": 314.2054,
    "EPHEMERIS_TYPE": 0, "CLASSIFICATION_TYPE": "U",
    "ELEMENT_SET_NO": 595, "REV_AT_EPOCH": 16553,
    "BSTAR": 0.00081723, "MEAN_MOTION_DOT": 0.00059265, "MEAN_MOTION_DDOT": 0,
}


class NoradTests(Sandbox):
    def options(self, extra="", *, catalog_ids="25544"):
        return self.toml_config(
            f'[norad]\nenabled = true\ncatalog_ids = "{catalog_ids}"\n' + extra)

    def test_alpha5_omm_matches_known_orbital_fields(self):
        body = omm_to_tle(json.dumps([OMM]).encode(), 100057)
        name, first, second, epoch = parse_tle(body, 100057, EPOCH + 5, 3600)
        self.assertEqual((name, first[2:7], second[2:7]), ("SOYUZ MS-TEST", "A0057", "A0057"))
        self.assertEqual((first[7:68], second[7:68]), tuple(row[7:68].decode()
                                                          for row in SAMPLE.splitlines()[1:]))
        self.assertAlmostEqual(epoch, EPOCH, places=3)
        self.assertEqual([catalog_field(i) for i in (99999, 100000, 180000, 230000, 339999)],
                         ["99999", "A0000", "J0000", "P0000", "Z9999"])
        with self.assertRaises(ValueError):
            catalog_field(340000)
        with self.assertRaises(FeedError):
            parse_tle(body, 100058, EPOCH + 5, 3600)

    def test_alpha5_rejects_invalid_omm(self):
        for update in ({"NORAD_CAT_ID": 25544}, {"EPHEMERIS_TYPE": 2},
                       {"MEAN_ELEMENT_THEORY": "SGP4-XP"}, {"REF_FRAME": "ITRF"},
                       {"MEAN_MOTION": float("inf")}, {"EPOCH": "2057-01-01T00:00:00"},
                       {"ECCENTRICITY": 0.999999999}):
            with self.subTest(update=update), self.assertRaises(FeedError):
                omm_to_tle(json.dumps([OMM | update]).encode(), 100057)

    def write_native_binding(self):
        renderer = self.root / "package path" / "xplanet2"
        renderer.parent.mkdir()
        renderer.write_text("#!/bin/sh\n"
                            '[ "$#" -eq 1 ] && [ "$1" = -version ] || exit 1\n'
                            "printf '%s\\n' 'TLE catalog IDs: Alpha-5'\n")
        renderer.chmod(0o700)
        directory = self.root / ".state" / "xplanet"
        directory.mkdir(mode=0o700, parents=True)
        binding = directory / "renderer.path"
        binding.write_text(f"{renderer}\n")
        binding.chmod(0o600)
        return binding, renderer

    def test_missing_native_binding_uses_legacy_renderer_discovery(self):
        binding, renderer = self.write_native_binding()
        binding.unlink()
        with patch("totalmarker.renderer_discovery.discover",
                   return_value=(str(renderer), "test legacy renderer")) as legacy:
            self.assertTrue(_renderer_supports_alpha5(self.fs))
        legacy.assert_called_once_with(self.root)

    def test_invalid_native_binding_does_not_probe_an_unrelated_renderer(self):
        binding, renderer = self.write_native_binding()
        with patch("totalmarker.renderer_discovery.discover") as legacy:
            with patch("totalmarker.features.norad.subprocess.run") as probe:
                for name, data, mode in (
                    ("insecure permissions", f"{renderer}\n".encode(), 0o644),
                    ("relative path", b"xplanet2\n", 0o600),
                    ("multiple paths", f"{renderer}\n{renderer}\n".encode(), 0o600),
                    ("missing terminator", str(renderer).encode(), 0o600),
                    ("overlong path", b"/" + b"x" * 4096 + b"\n", 0o600),
                ):
                    with self.subTest(case=name):
                        binding.write_bytes(data)
                        binding.chmod(mode)
                        self.assertFalse(_renderer_supports_alpha5(self.fs))

                outside = self.base / "external-binding"
                outside.write_text(f"{renderer}\n")
                outside.chmod(0o600)
                binding.unlink()
                binding.symlink_to(outside)
                self.assertFalse(_renderer_supports_alpha5(self.fs))
            probe.assert_not_called()
        legacy.assert_not_called()

    def test_alpha5_publish_preserves_numeric_identity_and_caches(self):
        settings = self.options(
            '[[norad.groups]]\nsource = "stations"\nname_contains = "SOYUZ"\n'
            '[[norad.profiles]]\ncatalog_id = 100057\ncaption = "Soyuz"\n')
        discovery = json.dumps([{"OBJECT_NAME": "SOYUZ MS-TEST", "NORAD_CAT_ID": 100057},
                                {"OBJECT_NAME": "SOYUZ UNREPRESENTABLE", "NORAD_CAT_ID": 340000}]).encode()
        transport = ScriptedTransport(Response(200, {}, discovery), Response(200, {}, SAMPLE),
                                      Response(200, {}, json.dumps([OMM]).encode()))
        self.write_native_binding()
        with patch("totalmarker.renderer_discovery.discover") as legacy:
            with patch("totalmarker.features.norad._renderer_supports_alpha5", wraps=_renderer_supports_alpha5):
                result = run(self.fs, settings, fetcher=Fetcher(transport), now=EPOCH + 10)
                cached = run(self.fs, settings, fetcher=Fetcher(transport), now=EPOCH + 11)
        legacy.assert_not_called()
        self.assertEqual((result.outcome, result.count, cached.outcome), ("changed", 2, "unchanged"))
        self.assertEqual(len(transport.calls), 3)
        self.assertIn("CATNR=100057&FORMAT=JSON", transport.calls[-1][0])
        self.assertIn(b'100057 "Soyuz"', self.fs.read(settings.norad.satellite))
        self.assertIn(b"1 A0057U", self.fs.read(settings.norad.satellite + ".tle"))
        saved = self.read_state(settings)["products"]["norad"]
        self.assertEqual(saved["selected_ids"], [25544, 100057])
        self.assertEqual(saved["skipped_unsupported_ids"], [340000])
        with patch("totalmarker.features.norad._renderer_supports_alpha5",
                   side_effect=AssertionError("saved freshness must not execute a renderer")):
            self.assertEqual(saved_norad_freshness(self.fs, settings, saved,
                                                   {"verified": True}, EPOCH + 11),
                             "current")

    def test_alpha5_provider_failure_retains_pre_upgrade_pair(self):
        settings = self.options(
            '[[norad.groups]]\nsource = "stations"\nname_contains = "SOYUZ"\n',
            catalog_ids="25544,20580")
        hubble = sample_for(20580, "HUBBLE")
        discovery = Response(200, {}, STATIONS_WITH_UNSUPPORTED_SOYUZ)
        before_transport = ScriptedTransport(
            discovery, Response(200, {}, SAMPLE), Response(200, {}, hubble))
        with patch("totalmarker.features.norad._renderer_supports_alpha5", return_value=False):
            initial = run(self.fs, settings, fetcher=Fetcher(before_transport), now=EPOCH + 10)
        self.assertEqual((initial.outcome, initial.count), ("changed", 2))
        paths = (settings.norad.satellite, settings.norad.satellite + ".tle")
        original = tuple(self.fs.read(path) for path in paths)

        failing = ScriptedTransport(
            discovery, Response(200, {}, SAMPLE), Response(200, {}, hubble), Response(503, {}))
        with patch("totalmarker.features.norad._renderer_supports_alpha5", return_value=True):
            failed = run(self.fs, settings, fetcher=Fetcher(failing), now=EPOCH + 8000)
        self.assertEqual(failed.outcome, "failed")
        self.assertIn("CATNR=100057&FORMAT=JSON", failing.calls[-1][0])
        self.assertEqual(failed.successful_at, initial.successful_at)
        self.assertEqual(tuple(self.fs.read(path) for path in paths), original)
        self.assertEqual(self.read_state(settings)["products"]["norad"]["selected_ids"],
                         [25544, 20580])

    def test_group_failure_after_alpha5_upgrade_does_not_mislabel_retained_ids(self):
        settings = self.options(
            '[[norad.groups]]\nsource = "stations"\nname_contains = "SOYUZ"\n')
        discovery = Response(200, {}, STATIONS_WITH_UNSUPPORTED_SOYUZ)
        initial_transport = ScriptedTransport(discovery, Response(200, {}, SAMPLE))
        with patch("totalmarker.features.norad._renderer_supports_alpha5", return_value=False):
            initial = run(self.fs, settings, fetcher=Fetcher(initial_transport), now=EPOCH + 10)
        self.assertIn("skipped unsupported catalog IDs 100057", initial.message)
        paths = settings.norad.satellite, settings.norad.satellite + ".tle"
        before = tuple(self.fs.read(path) for path in paths)

        class Failure:
            def fetch(self, url, **kwargs):
                if url != "https://celestrak.org/NORAD/elements/gp.php?GROUP=STATIONS&FORMAT=JSON":
                    raise AssertionError(url)
                raise DownloadError("HTTPS request failed")

        with patch("totalmarker.features.norad._renderer_supports_alpha5", return_value=True):
            failed = run(self.fs, settings, fetcher=Failure(), now=EPOCH + 8000)
            deferred = run(self.fs, settings, fetcher=Failure(), now=EPOCH + 8100)
            recovery = ScriptedTransport(discovery, Response(200, {}, SAMPLE),
                                         Response(200, {}, json.dumps([OMM]).encode()))
            self.assertEqual(tuple(self.fs.read(path) for path in paths), before)
            recovered = run(self.fs, settings, fetcher=Fetcher(recovery), now=EPOCH + 16000)

        self.assertEqual(failed.outcome, "failed")
        self.assertEqual(failed.successful_at, initial.successful_at)
        self.assertIn("CelesTrak STATIONS group discovery: HTTPS request failed", failed.message)
        for result in (failed, deferred):
            self.assertIn("group coverage not refreshed", result.message)
            self.assertNotIn("skipped unsupported catalog IDs", result.message)
            self.assertNotIn("339999", result.message)
        self.assertEqual((recovered.outcome, recovered.count), ("changed", 2))
        self.assertEqual(self.read_state(settings)["products"]["norad"]["skipped_unsupported_ids"], [])
        self.assertIn(b'100057 "SOYUZ MS-TEST"', self.fs.read(settings.norad.satellite))

    def test_hex_color_validation(self):
        settings = self.options('color = "0x12AbCf"\n')
        self.assertEqual(settings.norad.color, "0x12AbCf")
        for color in ("0x12345", "0x1234567", "0xZ23456", "0x123456 align=Left"):
            with self.subTest(color=color), self.assertRaisesRegex(ConfigError, "NORAD color"):
                self.options('[[norad.profiles]]\ncatalog_id = 25544\n'
                             f'color = "{color}"\n')

    def test_group_discovery_precedence_dedup_and_profile_styles(self):
        settings = self.options('''
[[norad.groups]]
source = "stations"
name_contains = "ISS"
color = "Blue"
[[norad.groups]]
source = "stations"
name_contains = "SOYUZ"
color = "0xD985C4"
trail = [-5, 0, 5]
align = "Below"
[[norad.profiles]]
catalog_id = 25544
caption = "Station"
color = "0xE196CE"
transparent = [0, 0, 0]
altcirc = 0
''')
        transport = ScriptedTransport(Response(200, {}, STATIONS),
                                      Response(200, {}, SAMPLE),
                                      Response(200, {}, sample_for(12345, "SOYUZ MS-TEST")))
        first = run(self.fs, settings, fetcher=Fetcher(transport), now=EPOCH + 10)
        self.assertEqual((first.outcome, first.count), ("changed", 2))
        selector = self.fs.read(settings.norad.satellite)
        self.assertIn(b'25544 "Station" color=0xE196CE', selector)
        self.assertIn(b'transparent={0,0,0} altcirc=0', selector)
        self.assertIn(b'12345 "SOYUZ MS-TEST" color=0xD985C4 trail={orbit,-5,0,5}', selector)
        self.assertIn(b'align=below', selector)
        self.assertEqual(selector.count(b"25544 "), 1)
        self.assertEqual(len(transport.calls), 3)
        self.assertIn("GROUP=STATIONS&FORMAT=JSON", transport.calls[0][0])
        again = run(self.fs, settings, fetcher=Fetcher(transport), now=EPOCH + 100)
        self.assertEqual(again.outcome, "unchanged")
        self.assertEqual(len(transport.calls), 3)

    def test_group_identity_accepts_sanitized_fallback_tle_name(self):
        settings = self.options('''
[[norad.groups]]
source = "stations"
name_contains = "ISS"
''', catalog_ids="")
        discovery = json.dumps([{"OBJECT_NAME": "ISS DISCOVERY NAME", "NORAD_CAT_ID": 25544}]).encode()
        for index, name in enumerate(('ISS "UNSAFE"', 'X' * 65)):
            transport = ScriptedTransport(Response(200, {}, discovery),
                                          Response(200, {}, sample_for(25544, name)))
            result = run(self.fs, settings, fetcher=Fetcher(transport), now=EPOCH + 10 + index * 8000)
            self.assertEqual(result.outcome, 'changed' if index == 0 else 'unchanged')
            self.assertEqual(result.count, 1)
            self.assertEqual(len(transport.calls), 2)
            if index == 0:
                self.assertIn(b'25544 "NORAD 25544"', self.fs.read(settings.norad.satellite))

    def test_oversized_discovery_retains_complete_previous_pair(self):
        old = self.options()
        run(self.fs, old, fetcher=Fetcher(ScriptedTransport(Response(200, {}, SAMPLE))),
            now=EPOCH + 10)
        before = (self.fs.read(old.norad.satellite), self.fs.read(old.norad.satellite + ".tle"))
        settings = self.options('''
[[norad.groups]]
source = "stations"
name_contains = "ISS"
''', catalog_ids="")
        rows = [{"OBJECT_NAME": "ISS TEST", "NORAD_CAT_ID": 10000 + index} for index in range(17)]
        transport = ScriptedTransport(Response(200, {}, json.dumps(rows).encode()))
        result = run(self.fs, settings, fetcher=Fetcher(transport), now=EPOCH + 8000)
        self.assertEqual(result.outcome, "failed")
        self.assertIn("exceeds 16", result.message)
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual((self.fs.read(old.norad.satellite), self.fs.read(old.norad.satellite + ".tle")), before)

    def test_cooldown_after_failure_keeps_provider_error_and_success_time(self):
        settings = self.options()
        run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(Response(200, {}, SAMPLE))),
            now=EPOCH + 10)
        failed = run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(Response(503, {}))),
                     now=EPOCH + 8000)
        self.assertEqual(failed.outcome, "failed")
        before = self.read_state(settings)["products"]["norad"]
        transport = ScriptedTransport()
        result = run(self.fs, settings, fetcher=Fetcher(transport), now=EPOCH + 8100)
        self.assertEqual(result.outcome, "unchanged")
        self.assertEqual(transport.calls, [])
        after = self.read_state(settings)["products"]["norad"]
        for key in ("last_outcome", "last_error", "successful_at", "attempted_at"):
            self.assertEqual(after[key], before[key], key)
        self.assertEqual(after["checked_at"], EPOCH + 8100)

    def test_cooldown_message_uses_configured_interval(self):
        settings = self.options("check_interval_hours = 4\n")
        run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(Response(503, {}))), now=EPOCH + 10)
        transport = ScriptedTransport()
        result = run(self.fs, settings, fetcher=Fetcher(transport), now=EPOCH + 8000)
        self.assertEqual(transport.calls, [])
        self.assertIn("14400-second", result.message)

    def test_incomplete_group_and_all_unsupported_ids_retain_last_good_pair(self):
        old = self.options()
        self.assertEqual(run(self.fs, old, fetcher=Fetcher(ScriptedTransport(
            Response(200, {}, SAMPLE))), now=EPOCH + 10).outcome, "changed")
        prior = self.fs.read(old.norad.satellite)
        settings = self.options('''
[[norad.groups]]
source = "stations"
name_contains = "SOYUZ"
''', catalog_ids="")
        bad = json.dumps([{"OBJECT_NAME": "SOYUZ TEST"}]).encode()
        failed = run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(
            Response(200, {}, bad))), now=EPOCH + 8000)
        self.assertEqual(failed.outcome, "failed")
        self.assertEqual(self.fs.read(settings.norad.satellite), prior)
        self.assertEqual(self.read_state(settings)["products"]["norad"]["count"], 1)
        six_digit = json.dumps([
            {"OBJECT_NAME": "SOYUZ NEW", "NORAD_CAT_ID": 100001}]).encode()
        failed = run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(
            Response(200, {}, six_digit))), now=EPOCH + 16000)
        self.assertEqual(failed.outcome, "failed")
        self.assertIn("100001", failed.message)
        self.assertIn("no representable TLE objects", failed.message)
        self.assertEqual(self.fs.read(settings.norad.satellite), prior)
        self.assertEqual(self.read_state(settings)["products"]["norad"]["count"], 1)
        self.assertEqual(failed.successful_at, EPOCH + 10)

    def test_group_skips_unsupported_id_with_persistent_partial_warning(self):
        settings = self.options('''
[[norad.groups]]
source = "stations"
name_contains = "ISS"
color = "Blue"
[[norad.profiles]]
catalog_id = 25544
caption = "ISS EXPLICIT"
color = "Gold"
''')
        group = json.dumps([
            {"OBJECT_NAME": "ISS (ZARYA)", "NORAD_CAT_ID": 25544},
            {"OBJECT_NAME": "ISS NEW", "NORAD_CAT_ID": 100057},
            {"OBJECT_NAME": "ISS (NAUKA)", "NORAD_CAT_ID": 49044},
        ]).encode()
        transport = ScriptedTransport(Response(200, {}, group),
                                      Response(200, {}, SAMPLE),
                                      Response(200, {}, sample_for(49044, "ISS (NAUKA)")))
        first = run(self.fs, settings, fetcher=Fetcher(transport), now=EPOCH + 10)
        self.assertEqual((first.outcome, first.count), ("changed", 2))
        self.assertIn("skipped unsupported catalog IDs 100057", first.message)
        self.assertIn("coverage is partial", first.message)
        record = self.read_state(settings)["products"]["norad"]
        self.assertEqual(record["selected_ids"], [25544, 49044])
        self.assertEqual(record["skipped_unsupported_ids"], [100057])
        self.assertIn(b'25544 "ISS EXPLICIT" color=Gold',
                      self.fs.read(settings.norad.satellite))
        self.assertNotIn(b"100057", self.fs.read(settings.norad.satellite))
        cached = run(self.fs, settings, fetcher=Fetcher(transport), now=EPOCH + 100)
        self.assertEqual((cached.outcome, cached.count), ("unchanged", 2))
        self.assertIn("coverage is partial", cached.message)
        self.assertEqual(len(transport.calls), 3)
        complete_group = json.dumps([
            {"OBJECT_NAME": "ISS (ZARYA)", "NORAD_CAT_ID": 25544},
            {"OBJECT_NAME": "ISS (NAUKA)", "NORAD_CAT_ID": 49044},
        ]).encode()
        complete_transport = ScriptedTransport(
            Response(200, {}, complete_group), Response(200, {}, SAMPLE),
            Response(200, {}, sample_for(49044, "ISS (NAUKA)")))
        complete = run(self.fs, settings, fetcher=Fetcher(complete_transport),
                       now=EPOCH + 8000)
        self.assertEqual((complete.outcome, complete.count), ("unchanged", 2))
        self.assertNotIn("coverage is partial", complete.message)
        self.assertEqual(self.read_state(settings)["products"]["norad"]
                         ["skipped_unsupported_ids"], [])

    def test_unsupported_soyuz_does_not_publish_empty_pair(self):
        settings = self.options('''
[[norad.groups]]
source = "stations"
name_contains = "SOYUZ"
''', catalog_ids="")
        transport = ScriptedTransport(Response(200, {}, STATIONS_WITH_UNSUPPORTED_SOYUZ))
        result = run(self.fs, settings, fetcher=Fetcher(transport), now=EPOCH + 10)
        self.assertEqual(result.outcome, "failed")
        self.assertIn("100057", result.message)
        self.assertIn("no representable TLE objects", result.message)
        self.assertEqual(len(transport.calls), 1)
        self.assertIn("GROUP=STATIONS&FORMAT=JSON", transport.calls[0][0])
        self.assertIsNone(self.fs.read(settings.norad.satellite))
        self.assertIsNone(self.fs.read(settings.norad.satellite + ".tle"))
        self.assertIsNone(result.successful_at)

    def test_unsupported_soyuz_preserves_explicit_iss_with_warning(self):
        settings = self.options('''
[[norad.groups]]
source = "stations"
name_contains = "SOYUZ"
[[norad.profiles]]
catalog_id = 25544
caption = "ISS EXPLICIT"
color = "Gold"
''')
        transport = ScriptedTransport(Response(200, {}, STATIONS_WITH_UNSUPPORTED_SOYUZ),
                                      Response(200, {}, SAMPLE))
        result = run(self.fs, settings, fetcher=Fetcher(transport), now=EPOCH + 10)
        self.assertEqual((result.outcome, result.count), ("changed", 1))
        self.assertIn("100057", result.message)
        self.assertIn("coverage is partial", result.message)
        self.assertEqual(self.read_state(settings)["products"]["norad"]
                         ["skipped_unsupported_ids"], [100057])
        selector = self.fs.read(settings.norad.satellite).splitlines()
        self.assertEqual(len(selector), 1)
        self.assertTrue(selector[0].startswith(b'25544 "ISS EXPLICIT" color=Gold '))
        tle_name, _, _, _ = parse_tle(self.fs.read(settings.norad.satellite + ".tle"),
                                      25544, EPOCH + 10, settings.norad.max_age)
        self.assertEqual(tle_name, "ISS (ZARYA)")
        self.assertEqual(len(transport.calls), 2)
        self.assertIn("GROUP=STATIONS&FORMAT=JSON", transport.calls[0][0])
        self.assertIn("CATNR=25544&FORMAT=TLE", transport.calls[1][0])

    def test_local_icon_required_and_cached_icon_checked(self):
        settings = self.options('''
[[norad.profiles]]
catalog_id = 25544
icon = "iss.png"
caption = ""
''')
        self.fs.write("images/iss.png", b"local fixture")
        transport = ScriptedTransport(Response(200, {}, SAMPLE),
                                      Response(200, {}, SAMPLE))
        self.assertEqual(run(self.fs, settings, fetcher=Fetcher(transport),
                             now=EPOCH + 10).outcome, "changed")
        self.assertIn(b'25544 ""', self.fs.read(settings.norad.satellite))
        self.assertIn(b'image=iss.png', self.fs.read(settings.norad.satellite))
        self.fs.unlink("images/iss.png")
        self.assertEqual(run(self.fs, settings, fetcher=Fetcher(transport),
                             now=EPOCH + 100).outcome, "failed")
        self.assertEqual(len(transport.calls), 1)
        corrected = self.options('''
[[norad.profiles]]
catalog_id = 25544
caption = ""
''')
        rebuilt = run(self.fs, corrected, fetcher=Fetcher(transport),
                      now=EPOCH + 8000)
        self.assertEqual(rebuilt.outcome, "changed")
        self.assertNotIn(b"image=iss.png", self.fs.read(corrected.norad.satellite))
        self.assertEqual(len(transport.calls), 2)

    def test_group_rejects_partial_collection(self):
        with self.assertRaisesRegex(FeedError, "incomplete"):
            parse_group(b'[{"OBJECT_NAME":"SOYUZ"}]')
        with self.assertRaisesRegex(FeedError, "JSON"):
            parse_group(b'[{"OBJECT_NAME":"SOYUZ","NORAD_CAT_ID":12345}')
        with self.assertRaisesRegex(FeedError, "duplicate"):
            parse_group(b'[{"OBJECT_NAME":"A","NORAD_CAT_ID":12345},'
                        b'{"OBJECT_NAME":"B","NORAD_CAT_ID":12345}]')

    def test_group_with_no_matching_members_fails_and_keeps_pair(self):
        original = self.options()
        run(self.fs, original, fetcher=Fetcher(ScriptedTransport(
            Response(200, {}, SAMPLE))), now=EPOCH + 10)
        old_pair = (self.fs.read(original.norad.satellite),
                    self.fs.read(original.norad.satellite + ".tle"))
        grouped = self.options('''
[[norad.groups]]
source = "stations"
name_contains = "NO SUCH OBJECT"
''', catalog_ids="")
        transport = ScriptedTransport(Response(200, {}, STATIONS))
        failed = run(self.fs, grouped, fetcher=Fetcher(transport), now=EPOCH + 8000)
        self.assertEqual(failed.outcome, "failed")
        self.assertIn("no available TLE objects", failed.message)
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual((self.fs.read(grouped.norad.satellite),
                          self.fs.read(grouped.norad.satellite + ".tle")), old_pair)

    def test_disabled_profile_and_group_are_not_selected(self):
        settings = self.options('''
[[norad.groups]]
source = "stations"
name_contains = "SOYUZ"
enabled = false
[[norad.profiles]]
catalog_id = 25544
enabled = false
''')
        transport = ScriptedTransport()
        result = run(self.fs, settings, fetcher=Fetcher(transport), now=EPOCH + 10)
        self.assertEqual((result.outcome, result.count), ("changed", 0))
        self.assertEqual(transport.calls, [])
        self.assertEqual(self.fs.read(settings.norad.satellite), b"")
        self.assertEqual(self.fs.read(settings.norad.satellite + ".tle"), b"")

    def test_disabling_final_profile_clears_old_pair_without_provider(self):
        original = self.options()
        first = run(self.fs, original, fetcher=Fetcher(ScriptedTransport(
            Response(200, {}, SAMPLE))), now=EPOCH + 10)
        self.assertEqual(first.count, 1)
        disabled = self.options('''
[[norad.profiles]]
catalog_id = 25544
enabled = false
''')
        transport = ScriptedTransport()
        empty = run(self.fs, disabled, fetcher=Fetcher(transport), now=EPOCH + 100)
        self.assertEqual((empty.outcome, empty.count), ("changed", 0))
        self.assertEqual((self.fs.read(disabled.norad.satellite),
                          self.fs.read(disabled.norad.satellite + ".tle")), (b"", b""))
        self.assertEqual(self.read_state(disabled)["products"]["norad"]["selected_ids"], [])
        retained = run(self.fs, disabled, fetcher=Fetcher(transport), now=EPOCH + 8000)
        self.assertEqual((retained.outcome, retained.count), ("unchanged", 0))
        self.assertEqual(transport.calls, [])

    def test_disabling_final_group_discovered_profile_clears_pair(self):
        original = self.options('''
[[norad.groups]]
source = "stations"
name_contains = "SOYUZ"
''', catalog_ids="")
        initial = run(self.fs, original, fetcher=Fetcher(ScriptedTransport(
            Response(200, {}, STATIONS),
            Response(200, {}, sample_for(12345, "SOYUZ MS-TEST")))),
            now=EPOCH + 10)
        self.assertEqual((initial.outcome, initial.count), ("changed", 1))
        self.assertIn(b'12345 "SOYUZ MS-TEST"',
                      self.fs.read(original.norad.satellite))
        disabled = self.options('''
[[norad.groups]]
source = "stations"
name_contains = "SOYUZ"
[[norad.profiles]]
catalog_id = 12345
enabled = false
''', catalog_ids="")
        transport = ScriptedTransport(Response(200, {}, STATIONS))
        empty = run(self.fs, disabled, fetcher=Fetcher(transport), now=EPOCH + 8000)
        self.assertEqual((empty.outcome, empty.count), ("changed", 0))
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual((self.fs.read(disabled.norad.satellite),
                          self.fs.read(disabled.norad.satellite + ".tle")), (b"", b""))
        self.assertEqual(self.read_state(disabled)["products"]["norad"]["selected_ids"], [])
        cached = run(self.fs, disabled, fetcher=Fetcher(transport), now=EPOCH + 8100)
        self.assertEqual((cached.outcome, cached.count), ("unchanged", 0))
        self.assertEqual(len(transport.calls), 1)

    def test_previous_state_without_attempt_timestamp_uses_fetch_time(self):
        original = self.options()
        transport = ScriptedTransport(Response(200, {}, SAMPLE))
        first = run(self.fs, original, fetcher=Fetcher(transport), now=EPOCH + 10)
        self.assertEqual(first.outcome, "changed")
        state = self.read_state(original)
        state["products"]["norad"].pop("attempted_at")
        self.fs.write(original.state, json_bytes(state))
        changed = self.options('color = "Orange"\n')
        deferred = run(self.fs, changed, fetcher=Fetcher(transport), now=EPOCH + 100)
        self.assertEqual(deferred.outcome, "unchanged")
        self.assertEqual(deferred.successful_at, first.successful_at)
        self.assertEqual(len(transport.calls), 1)

    def test_style_change_waits_for_provider_update(self):
        original = self.options()
        transport = ScriptedTransport(Response(200, {}, SAMPLE),
                                      Response(200, {}, SAMPLE))
        first = run(self.fs, original, fetcher=Fetcher(transport), now=EPOCH + 10)
        self.assertEqual(first.outcome, "changed")
        before = self.fs.read(original.norad.satellite)
        changed = self.options('color = "Orange"\n')
        deferred = run(self.fs, changed, fetcher=Fetcher(transport), now=EPOCH + 100)
        self.assertEqual(deferred.outcome, "unchanged")
        self.assertEqual(deferred.successful_at, first.successful_at)
        self.assertEqual(self.fs.read(changed.norad.satellite), before)
        self.assertEqual(len(transport.calls), 1)
        refreshed = run(self.fs, changed, fetcher=Fetcher(transport), now=EPOCH + 8000)
        self.assertEqual(refreshed.outcome, "changed")
        self.assertIn(b"color=Orange", self.fs.read(changed.norad.satellite))
        self.assertEqual(len(transport.calls), 2)

    def test_group_only_selection_and_response_limit(self):
        settings = self.options('''
group_max_bytes = 2048
[[norad.groups]]
source = "stations"
name_contains = "SOYUZ"
''', catalog_ids="")
        class LimitsTransport(ScriptedTransport):
            def __init__(self, *responses):
                super().__init__(*responses)
                self.limits = []
            def request(self, url, headers, timeout, max_bytes):
                self.limits.append(max_bytes)
                return super().request(url, headers, timeout, max_bytes)
        transport = LimitsTransport(Response(200, {}, STATIONS),
                                    Response(200, {}, sample_for(12345, "SOYUZ MS-TEST")))
        result = run(self.fs, settings, fetcher=Fetcher(transport), now=EPOCH + 10)
        self.assertEqual((result.outcome, result.count), ("changed", 1))
        self.assertEqual(transport.limits, [2048, settings.norad.max_bytes])
        self.assertIn(b'12345 "SOYUZ MS-TEST"',
                      self.fs.read(settings.norad.satellite))
        before = self.fs.read(settings.norad.satellite)
        renamed = ScriptedTransport(Response(200, {}, STATIONS),
                                    Response(200, {}, sample_for(12345, "RENAMED")))
        failed = run(self.fs, settings, fetcher=Fetcher(renamed), now=EPOCH + 8000)
        self.assertEqual(failed.outcome, "failed")
        self.assertEqual(self.fs.read(settings.norad.satellite), before)

    def test_corrupted_selected_id_state_is_rejected(self):
        settings = self.options()
        run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(
            Response(200, {}, SAMPLE))), now=EPOCH + 10)
        state = self.read_state(settings)
        state["products"]["norad"]["selected_ids"] = ["25544"]
        self.fs.write(settings.state, json_bytes(state))
        with self.assertRaisesRegex(StorageError, "selected IDs"):
            run(self.fs, settings, now=EPOCH + 100)
        state["products"]["norad"]["selected_ids"] = [25544]
        state["products"]["norad"]["skipped_unsupported_ids"] = ["100057"]
        self.fs.write(settings.state, json_bytes(state))
        with self.assertRaisesRegex(StorageError, "skipped IDs"):
            run(self.fs, settings, now=EPOCH + 100)

    def test_interrupted_fetch_retains_provider_attempt_time(self):
        settings = self.options()
        class InterruptedFetcher:
            def fetch(self, *args, **kwargs):
                raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            run(self.fs, settings, fetcher=InterruptedFetcher(), now=EPOCH + 10)
        self.assertEqual(self.read_state(settings)["products"]["norad"]["attempted_at"],
                         EPOCH + 10)
        transport = ScriptedTransport()
        deferred = run(self.fs, settings, fetcher=Fetcher(transport), now=EPOCH + 100)
        self.assertEqual(deferred.outcome, "failed")
        self.assertEqual(transport.calls, [])

    def test_valid_tle_and_paired_cache(self):
        settings = self.options()
        transport = ScriptedTransport(Response(200, {"content-type": "text/plain"}, SAMPLE))
        first = run(self.fs, settings, fetcher=Fetcher(transport), now=EPOCH + 10)
        self.assertEqual(first.outcome, "changed")
        self.assertEqual(first.count, 1)
        selector = self.fs.read(settings.norad.satellite)
        tle = self.fs.read(settings.norad.satellite + ".tle")
        self.assertIn(b'25544 "ISS (ZARYA)"', selector)
        self.assertEqual(tle, SAMPLE.replace(b"             \n", b"\n", 1))
        self.assertIn(b"NORAD Information Last Updated", self.fs.read(settings.labels))
        self.assertEqual(len(transport.calls), 1)
        self.assertIn("CATNR=25544&FORMAT=TLE", transport.calls[0][0])
        again = run(self.fs, settings, fetcher=Fetcher(transport), now=EPOCH + 100)
        self.assertEqual(again.outcome, "unchanged")
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(self.fs.read(settings.norad.satellite), selector)

    def test_bad_checksum_keeps_last_good_pair(self):
        settings = self.options()
        first = run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(
            Response(200, {}, SAMPLE))), now=EPOCH + 10)
        self.assertEqual(first.outcome, "changed")
        before = self.fs.read(settings.norad.satellite + ".tle")
        corrupted = SAMPLE.replace(b"0  5959", b"0  5950")
        result = run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(
            Response(200, {}, corrupted))), now=EPOCH + 8000)
        self.assertEqual(result.outcome, "failed")
        self.assertEqual(self.fs.read(settings.norad.satellite + ".tle"), before)
        self.assertEqual(self.read_state(settings)["products"]["norad"]["count"], 1)

    def test_missing_tle_waits_for_provider_interval_before_refetch(self):
        settings = self.options()
        transport = ScriptedTransport(Response(200, {}, SAMPLE),
                                      Response(200, {}, SAMPLE))
        client = Fetcher(transport)
        first = run(self.fs, settings, fetcher=client, now=EPOCH + 10)
        expected = self.fs.read(settings.norad.satellite + ".tle")
        self.fs.unlink(settings.norad.satellite + ".tle")
        deferred = run(self.fs, settings, fetcher=client, now=EPOCH + 70)
        self.assertEqual((first.outcome, deferred.outcome), ("changed", "failed"))
        self.assertEqual(len(transport.calls), 1)
        rebuilt = run(self.fs, settings, fetcher=client, now=EPOCH + 8000)
        self.assertEqual(rebuilt.outcome, "changed")
        self.assertEqual(len(transport.calls), 2)
        self.assertEqual(self.fs.read(settings.norad.satellite + ".tle"), expected)

    def test_second_catalog_failure_retains_complete_previous_pair(self):
        settings = self.options(catalog_ids="25544,20580")
        lines = SAMPLE.decode("ascii").splitlines()
        for index in (1, 2):
            line = lines[index][:2] + "20580" + lines[index][7:68]
            checksum = sum(int(ch) if ch.isdigit() else ch == "-"
                           for ch in line) % 10
            lines[index] = line + str(checksum)
        second_tle = ("\n".join(lines) + "\n").encode("ascii")
        transport = ScriptedTransport(Response(200, {}, SAMPLE),
                                      Response(200, {}, second_tle),
                                      Response(200, {}, SAMPLE),
                                      Response(403, {}, b"Forbidden"))
        client = Fetcher(transport)
        initial = run(self.fs, settings, fetcher=client, now=EPOCH + 10)
        self.assertEqual((initial.outcome, initial.count), ("changed", 2))
        before_pair = (self.fs.read(settings.norad.satellite),
                       self.fs.read(settings.norad.satellite + ".tle"))
        failed = run(self.fs, settings, fetcher=client, now=EPOCH + 8000)
        self.assertEqual(failed.outcome, "failed")
        self.assertEqual(len(transport.calls), 4)
        self.assertEqual(failed.successful_at, initial.successful_at)
        self.assertEqual((self.fs.read(settings.norad.satellite),
                          self.fs.read(settings.norad.satellite + ".tle")), before_pair)

    def test_failed_catalog_does_not_block_other_object_and_only_expired_rows_retire(self):
        settings = self.options(catalog_ids="25544,20580")
        lines = SAMPLE.decode("ascii").splitlines()
        second = ["HUBBLE"]
        for i, old in enumerate(lines[1:]):
            changed = old[:2] + "20580" + old[7:68]
            if i == 0:
                epoch = float(changed[20:32])
                changed = changed[:20] + f"{epoch + 2:012.8f}" + changed[32:]
            checksum = sum(int(ch) if ch.isdigit() else ch == "-" for ch in changed) % 10
            second.append(changed + str(checksum))
        ahead_tle = ("\n".join(second) + "\n").encode("ascii")
        nearer_tle = ahead_tle.replace(b"HUBBLE", b"Hubble")
        age = settings.norad.max_age
        start = EPOCH + age - 100
        transport = ScriptedTransport(Response(200, {}, SAMPLE),
                                      Response(200, {}, ahead_tle),
                                      Response(403, {}, b"Forbidden"),
                                      Response(200, {}, nearer_tle))
        client = Fetcher(transport)
        first = run(self.fs, settings, fetcher=client, now=start)
        self.assertEqual((first.outcome, first.count), ("changed", 2))
        result = run(self.fs, settings, fetcher=client, now=start + 8000)
        self.assertEqual((result.outcome, result.count, result.successful_at),
                         ("failed", 1, start))
        self.assertEqual(len(transport.calls), 4)
        self.assertIn("NORAD 25544", result.message)
        self.assertEqual(self.fs.read(settings.norad.satellite + ".tle"), nearer_tle)
        self.assertEqual(self.read_state(settings)["products"]["norad"]["partial_ids"], [25544])
        self.assertIn(b"color=Red", self.fs.read(settings.labels))

    def test_failed_refresh_with_new_renderer_still_withdraws_expired_saved_rows(self):
        settings = self.options(
            '[[norad.groups]]\nsource = "stations"\nname_contains = "SOYUZ"\n')
        discovery = Response(200, {}, STATIONS_WITH_UNSUPPORTED_SOYUZ)
        with patch("totalmarker.features.norad._renderer_supports_alpha5", return_value=False):
            initial = run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(
                discovery, Response(200, {}, SAMPLE))), now=EPOCH + 10)
        self.assertEqual(initial.count, 1)
        with patch("totalmarker.features.norad._renderer_supports_alpha5", return_value=True):
            failed = run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(
                DownloadError("HTTPS request failed"))), now=EPOCH + settings.norad.max_age + 1)
        self.assertEqual((failed.outcome, failed.count, failed.successful_at),
                         ("failed", 0, initial.successful_at))
        self.assertIn("expired NORAD elements withdrawn", failed.message)
        self.assertEqual(self.fs.read(settings.norad.satellite), b"")
        self.assertEqual(self.fs.read(settings.norad.satellite + ".tle"), b"")

    def test_disabled_and_unsupported_catalog(self):
        settings = self.toml_config()
        self.assertEqual(run(self.fs, settings).outcome, "disabled")
        self.assertIsNone(self.fs.read(settings.state))
        with self.assertRaisesRegex(ConfigError, "between 1 and 339999"):
            self.options(catalog_ids="340000")

    def test_numeric_orbital_fields_reject_checksum_correct_garbage(self):
        lines = SAMPLE.decode("ascii").splitlines()
        def mutate(field, value):
            second = lines[2]
            start, end = field
            second = second[:start] + value + second[end:68]
            check = sum(int(ch) if ch.isdigit() else ch == "-"
                        for ch in second) % 10
            return ("\n".join((lines[0], lines[1], second + str(check))) + "\n").encode()
        for field, value in (((8, 16), "ABCDEFGH"),
                             ((8, 16), "999.9999"),
                             ((52, 63), " 0.00000000")):
            with self.subTest(value=value), self.assertRaisesRegex(FeedError, "orbital"):
                parse_tle(mutate(field, value), 25544, EPOCH + 10, 14 * 86400)

    def test_cached_tle_expiry_forces_fetch_without_freshness_advance(self):
        settings = self.options()
        transport = ScriptedTransport(Response(200, {}, SAMPLE),
                                      Response(403, {"content-type": "text/plain"}, b"Forbidden"))
        client = Fetcher(transport)
        first_now = EPOCH + settings.norad.max_age - 60
        first = run(self.fs, settings, fetcher=client, now=first_now)
        self.assertEqual(first.outcome, "changed")
        second = run(self.fs, settings, fetcher=client, now=first_now + 120)
        self.assertEqual(second.outcome, "failed")
        self.assertEqual(len(transport.calls), 1)
        self.assertIn("expired NORAD elements withdrawn", second.message)
        self.assertEqual(self.fs.read(settings.norad.satellite + ".tle"), b"")
        second = run(self.fs, settings, fetcher=client, now=first_now + 8000)
        self.assertEqual(second.outcome, "failed")
        self.assertEqual(len(transport.calls), 2)
        self.assertEqual(second.successful_at, first.successful_at)
        self.assertEqual(self.fs.read(settings.norad.satellite + ".tle"), b"")

    def test_prior_version_invalid_tle_cache_forces_fetch(self):
        settings = self.options()
        first = run(self.fs, settings, fetcher=Fetcher(ScriptedTransport(
            Response(200, {}, SAMPLE))), now=EPOCH + 10)
        self.assertEqual(first.outcome, "changed")
        selector = self.fs.read(settings.norad.satellite)
        lines = self.fs.read(settings.norad.satellite + ".tle").decode().splitlines()
        altered = lines[2][:8] + "ABCDEFGH" + lines[2][16:68]
        checksum = sum(int(ch) if ch.isdigit() else ch == "-"
                       for ch in altered) % 10
        lines[2] = altered + str(checksum)
        invalid_tle = ("\n".join(lines) + "\n").encode()
        # Model a checksum-correct pair and matching state from the previous
        # release, whose parser accepted this nonnumeric inclination.
        self.fs.write(settings.norad.satellite + ".tle", invalid_tle)
        state = self.read_state(settings)
        record = state["products"]["norad"]
        record["tle_sha256"] = hashlib.sha256(invalid_tle).hexdigest()
        record["body_sha256"] = hashlib.sha256(
            selector + b"\0" + invalid_tle).hexdigest()
        self.fs.write(settings.state, json_bytes(state))
        before_success = record["successful_at"]
        transport = ScriptedTransport(Response(
            403, {"content-type": "text/plain"}, b"Forbidden"))
        result = run(self.fs, settings, fetcher=Fetcher(transport), now=EPOCH + 8000)
        self.assertEqual(result.outcome, "failed")
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(result.successful_at, before_success)
        self.assertEqual(self.fs.read(settings.norad.satellite + ".tle"), invalid_tle)

    def test_not_modified_without_validators_never_rejuvenates_stale_tle(self):
        settings = self.options()
        transport = ScriptedTransport(Response(200, {}, SAMPLE),
                                      Response(304, {}, b""))
        client = Fetcher(transport)
        first_now = EPOCH + settings.norad.max_age - 60
        first = run(self.fs, settings, fetcher=client, now=first_now)
        second = run(self.fs, settings, fetcher=client, now=first_now + 120)
        self.assertEqual(second.outcome, "failed")
        self.assertEqual(len(transport.calls), 1)
        second = run(self.fs, settings, fetcher=client, now=first_now + 8000)
        self.assertEqual(second.outcome, "failed")
        self.assertEqual(len(transport.calls), 2)
        self.assertEqual(second.successful_at, first.successful_at)

    def test_enabled_cli_success_then_provider_failure(self):
        from totalmarker.cli import main
        settings = self.options()
        transport = ScriptedTransport(Response(200, {}, SAMPLE),
                                      Response(403, {"content-type": "text/plain"}, b"Forbidden"))
        with patch("totalmarker.features.norad.Fetcher", return_value=Fetcher(transport)):
            with patch("totalmarker.features.norad.time.time",
                       side_effect=[EPOCH + 10, EPOCH + 8000]):
                outputs = []
                for _ in range(2):
                    stream = StringIO()
                    with redirect_stdout(stream):
                        code = main(["--root", str(self.root), "--config", "config.toml", "norad"])
                    outputs.append((code, json.loads(stream.getvalue())))
        self.assertEqual([code for code, _ in outputs], [0, 1])
        self.assertEqual([body["outcome"] for _, body in outputs], ["changed", "failed"])
        self.assertEqual(outputs[1][1]["successful_at"],
                         outputs[0][1]["successful_at"])

    def test_parser_rejects_wrong_id_and_stale_epoch(self):
        with self.assertRaises(FeedError):
            parse_tle(SAMPLE, 20580, EPOCH + 10, 14 * 86400)
        with self.assertRaisesRegex(FeedError, "freshness"):
            parse_tle(SAMPLE, 25544, EPOCH + 15 * 86400, 14 * 86400)
