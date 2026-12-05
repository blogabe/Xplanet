import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from totalmarker import personal_layer


def document(points):
    return json.dumps({"schema_version": 1, "points": points}, ensure_ascii=True).encode()


def sample(**overrides):
    return {
        "id": "one",
        "latitude_deg": 20.125,
        "longitude_deg": -105.75,
        "label": "Test # tag 75%",
        **overrides,
    }


class PersonalLayerTests(unittest.TestCase):
    def test_coordinates_labels_and_order_are_canonical(self):
        one = sample(id="zulu", latitude_deg=-90, longitude_deg=180, label="Test # tag 75%")
        two = sample(id="alpha", latitude_deg=-0.0, longitude_deg=-180, label="São Félix")
        initial = personal_layer.marker_bytes(personal_layer.parse(document([one, two])))
        reversed_order = personal_layer.marker_bytes(personal_layer.parse(document([two, one])))
        self.assertEqual(initial, reversed_order)
        self.assertEqual(
            initial.decode().splitlines()[1:],
            [
                '0 -180 "São Félix" color=0xE6EEF5 align=right symbolsize=3',
                '-90 180 "Test # tag 75%" color=0xE6EEF5 align=right symbolsize=3',
            ],
        )
        precision = personal_layer.parse(document([sample(latitude_deg=0.000001)]))
        self.assertEqual(precision[0].latitude, "0.000001")

    def test_wrong_values_are_refused_without_rewriting_authored_input(self):
        for patch_values in (
            {"latitude_deg": 90.000001},
            {"longitude_deg": -180.000001},
            {"longitude_deg": "34"},
            {"latitude_deg": True},
            {"latitude_deg": 2.0000001},
            {"latitude_deg": float("nan")},
            {"latitude_deg": float("inf")},
            {"label": "two\nlines"},
            {"label": "\x00 "},
            {"label": 'a "quote"'},
            {"label": "a\\b"},
            {"label": "end "},
            {"label": "é" * 81},
            {"label": "\ud800"},
            {"label": ""},
            {"id": "../directory"},
            {"id": "CAPITALS"},
            {"address": "not a supported data field"},
            {"contact": "not supported"},
            {"photo": "not supported"},
            {"time_zone": None},
            {"time_zone": "../file"},
            {"time_zone": "/etc/localtime"},
            {"time_zone": "posix/America/Los_Angeles"},
            {"time_zone": "America/Does_Not_Exist"},
        ):
            with self.subTest(patch_values=patch_values), self.assertRaises(ValueError):
                personal_layer.parse(document([sample(**patch_values)]))
        with self.assertRaisesRegex(ValueError, "duplicate point"):
            personal_layer.parse(document([sample(), sample()]))
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            personal_layer.parse(b'{"schema_version":1,"schema_version":1,"points":[]}')
        enormous_exponent = document([sample()]).replace(b"20.125", b"1e999999999999999999999")
        with self.assertRaises(ValueError):
            personal_layer.parse(enormous_exponent)
        with self.assertRaises(ValueError):
            personal_layer.parse(document([sample(id=f"point-{i}") for i in range(129)]))

    def test_frozen_time_uses_explicit_utc_and_iana_dst(self):
        try:
            ZoneInfo("America/Los_Angeles")
            ZoneInfo("Asia/Kathmandu")
            ZoneInfo("UTC")
        except ZoneInfoNotFoundError:
            self.skipTest("no system tzdata")
        points = personal_layer.parse(
            document(
                [
                    sample(id="pacific", time_zone="America/Los_Angeles", label="Pacific 75%"),
                    sample(id="nepal", time_zone="Asia/Kathmandu", label="Nepal"),
                    sample(id="utc", time_zone="UTC", label="UTC"),
                ]
            )
        )
        before = personal_layer.marker_bytes(
            points,
            personal_layer.utc("2026-03-08T09:59:59Z"),
        ).decode()
        after = personal_layer.marker_bytes(
            points,
            personal_layer.utc("2026-03-08T10:00:00Z"),
        ).decode()
        self.assertIn('"Pacific 75% 01:59 PST"', before)
        self.assertIn('"Pacific 75% 03:00 PDT"', after)
        self.assertIn('"UTC 10:00 UTC"', after)
        self.assertIn('"Nepal 15:45 +0545"', after)
        self.assertNotIn("timezone=", after)
        self.assertEqual(
            after,
            personal_layer.marker_bytes(
                points,
                personal_layer.utc("2026-03-08T10:00:00Z"),
            ).decode(),
        )
        for invalid in ("2026-03-08", "2026-03-08T02:30:00-08:00", "2026-03-08T10:00:00.2Z"):
            with self.assertRaises(ValueError):
                personal_layer.utc(invalid)

    def test_dynamic_labels_escape_percent_without_reading_host_time(self):
        if not (personal_layer.RENDERER_TZDIR / "UTC").is_file():
            self.skipTest("renderer system zoneinfo unavailable")
        points = personal_layer.parse(document([sample(time_zone="UTC")]))
        out = personal_layer.marker_bytes(points).decode()
        self.assertIn('"Test # tag 75%% %H:%M %Z"', out)
        self.assertIn('timezone="UTC"', out)

    def test_cli_uses_an_explicit_destination_and_preserves_last_good(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, output = root / "points.json", root / "private.markers"
            source.write_bytes(document([sample()]))
            self.assertEqual(personal_layer.main([str(source), "--output", str(output)]), 0)
            expected = output.read_bytes()
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
            source.write_bytes(document([sample(latitude_deg=99)]))
            self.assertEqual(personal_layer.main([str(source), "--output", str(output)]), 2)
            self.assertEqual(output.read_bytes(), expected)

            source.write_bytes(document([sample()]))
            self.assertEqual(personal_layer.main([str(source), "--output", str(source)]), 2)
            self.assertEqual(source.read_bytes(), document([sample()]))
            with (
                patch.object(personal_layer.os, "replace", side_effect=OSError(5, "fixture error")),
                self.assertRaises(OSError),
            ):
                personal_layer.publish(source, output, b"not written")
            self.assertEqual(output.read_bytes(), expected)
            self.assertEqual(list(root.glob(".xplanet-personal-*")), [])

    @unittest.skipUnless(os.name == "posix", "Unix symbolic-link permissions")
    def test_input_and_output_symlinks_are_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, output = root / "points.json", root / "output.markers"
            alias = root / "alias.json"
            source.write_bytes(document([sample()]))
            alias.symlink_to(source)
            with self.assertRaises(ValueError):
                personal_layer.load(alias)
            other = root / "other.txt"
            other.write_bytes(b"keep this")
            output.symlink_to(other)
            with self.assertRaises(ValueError):
                personal_layer.publish(source, output, b"do not move")
            self.assertTrue(output.is_symlink())
            self.assertEqual(other.read_bytes(), b"keep this")
