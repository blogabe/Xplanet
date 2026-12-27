from dataclasses import replace
import tomllib
import unittest

from configurator.camera_clock import patch_controls, read_controls


SOURCE = """# My order and comments
schema_version = 1

[clock] # Timestamp note
utc = "2026-12-04T03:02:00Z" # Keep this hint

[camera] # Camera comments
projection  = 'globe'  # don't reformat my file
latitude_deg = 20 # south is negative
longitude_deg = -105
roll_deg = 7

[maps]
solid_rgb = [83, 133, 167]
[output]
width = 640
height = 480
"""


class CameraClockTests(unittest.TestCase):
    def test_camera_edit_only_changes_selected_scalar_bytes(self):
        result = patch_controls(SOURCE, replace(read_controls(SOURCE), projection="orthographic"))
        self.assertEqual(result, SOURCE.replace("'globe'", '"orthographic"'))
        self.assertEqual(patch_controls(SOURCE, read_controls(SOURCE)), SOURCE)

    def test_camera_and_clock_edit_preserve_map_quality_bytes(self):
        source = SOURCE.replace("[maps]", '[maps]\nquality  = "linear" # Opt in')
        edited = patch_controls(
            source,
            replace(read_controls(source), projection="orthographic", utc="2026-12-07T00:00:00Z"),
        )
        self.assertEqual(
            edited,
            source.replace("'globe'", '"orthographic"').replace(
                "2026-12-04T03:02:00Z", "2026-12-07T00:00:00Z"
            ),
        )

    def test_camera_and_clock_edit_preserve_primary_maps_bytes(self):
        source = SOURCE.replace(
            "solid_rgb = [83, 133, 167]",
            'day = "day.png"\ncloud = "cloud.png"\nbounds_deg = [40, -180, -30, 180]\n'
            "bounds_fallback_rgb = [12, 34, 56] # outside region\ncloud_ssec = true",
        )
        edited = patch_controls(
            source,
            replace(read_controls(source), projection="orthographic", utc="2026-12-07T00:00:00Z"),
        )
        self.assertEqual(
            edited,
            source.replace("'globe'", '"orthographic"').replace(
                "2026-12-04T03:02:00Z", "2026-12-07T00:00:00Z"
            ),
        )

    def test_incompatible_projection_requires_explicit_radius_removal(self):
        original = SOURCE.replace("roll_deg = 7", "radius_percent = 45 # my framing\nroll_deg = 7")
        controls = read_controls(original)
        self.assertTrue(controls.has_radius)
        for projection in ("lambert", "mercator", "rectangular"):
            with self.subTest(projection=projection):
                edited = replace(controls, projection=projection)
                with self.assertRaisesRegex(ValueError, "camera.radius_percent"):
                    patch_controls(original, edited)
                result = patch_controls(original, edited, clear_radius=True)
                self.assertEqual(
                    result,
                    original.replace("'globe'", f'"{projection}"').replace(
                        "radius_percent = 45 # my framing", "# my framing"
                    ),
                )
        compatible = replace(controls, projection="orthographic")
        self.assertIn(
            "radius_percent = 45", patch_controls(original, compatible, clear_radius=True)
        )

    def test_clear_coordinate_and_switch_between_live_and_fixed(self):
        live = patch_controls(SOURCE, replace(read_controls(SOURCE), latitude="", live=True))
        self.assertNotIn("clock", tomllib.loads(live))
        self.assertNotIn("latitude_deg", tomllib.loads(live)["camera"])
        for comment in ("# Timestamp note", "# Keep this hint", "# south is negative"):
            self.assertIn(comment, live)
        fixed = patch_controls(
            live, replace(read_controls(live), live=False, utc="2026-12-06T05:01:02Z")
        )
        self.assertEqual(tomllib.loads(fixed)["clock"]["utc"], "2026-12-06T05:01:02Z")
        self.assertEqual(tomllib.loads(fixed)["camera"]["roll_deg"], 7)

    def test_fixed_clock_edit_preserves_seed_but_live_refuses_to_remove_it(self):
        original = SOURCE.replace("[camera]", "seed = 5\n\n[camera]")
        controls = read_controls(original)
        updated = patch_controls(original, replace(controls, utc="2026-12-07T00:00:00Z"))
        self.assertEqual(tomllib.loads(updated)["clock"]["seed"], 5)
        with self.assertRaisesRegex(ValueError, "extra"):
            patch_controls(original, replace(controls, live=True))

    def test_new_camera_sections_and_coordinate_fields(self):
        original = "schema_version = 1\n[maps]\nsolid_rgb = [25, 25, 25]"
        edited = patch_controls(original, replace(read_controls(original), longitude="90"))
        self.assertTrue(edited.startswith(original))
        self.assertEqual(tomllib.loads(edited)["camera"], {"longitude_deg": 90.0})
        camera = "[camera] # mine\nroll_deg = 5\n"
        self.assertEqual(
            patch_controls(camera, replace(read_controls(camera), latitude="-15")),
            "[camera] # mine\nlatitude_deg = -15.0\nroll_deg = 5\n",
        )

    def test_rejects_out_of_range_invalid_and_nonstandard_layouts(self):
        controls = read_controls(SOURCE)
        for changes in (
            {"latitude": "91"},
            {"longitude": "nan"},
            {"longitude": "-361"},
            {"utc": "2026-02-30T00:00:00Z"},
            {"utc": "2026-12-06T00:00:00+00:00"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                patch_controls(SOURCE, replace(controls, **changes))
        unusual = 'camera = { projection = "globe", roll_deg = 5 }\n'
        with self.assertRaisesRegex(ValueError, "directly"):
            patch_controls(unusual, replace(read_controls(unusual), projection="mercator"))
        fake_header = 'note = """\n[camera]\nprojection = "globe"\n"""\n'
        with self.assertRaises(ValueError):
            patch_controls(
                fake_header + unusual, replace(read_controls(unusual), projection="peters")
            )

    def test_keeps_crlf_and_no_final_newline_when_updating_existing_scalar(self):
        original = "[camera]\r\nlongitude_deg = 0"
        updated = patch_controls(original, replace(read_controls(original), longitude="15"))
        self.assertEqual(updated, "[camera]\r\nlongitude_deg = 15.0")
