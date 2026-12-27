"""Advanced requirements are stable IDs, not a second renderer value parser."""

import json
from pathlib import Path
import tempfile
import unittest
from configurator.declarative import DEFAULT_TOML_SOURCE, SceneSession
from configurator.scene_features import (
    required_scene_features,
    CONDITIONAL_SPICE_FEATURES,
    CONDITIONAL_FREETYPE_FEATURES,
)
from configurator.resources import scene_feature_ids
from tests.configurator.test_declarative_editor import fake_renderer


CASES = (
    (
        "ephemeris.jpl_file",
        '[ephemeris]\njpl_file="ephemeris/de405.405"\n',
        {"ephemeris": {"jpl_file": None}},
    ),
    (
        "system.body_appearance.v1",
        "[system.bodies.moon.maps]\nno_default_map=true\n",
        {"system": {"bodies": {"moon": {"maps": {}}}}},
    ),
    (
        "system.body_appearance.v1",
        "[system.bodies.earth.lighting]\ntwilight_deg=1\n",
        {"system": {"bodies": {"earth": {"lighting": None}}}},
    ),
    (
        "system.body_appearance.v1",
        "[system.defaults.maps]\ncloud_gamma=1\n",
        {"system": {"defaults": {"maps": {}}}},
    ),
    (
        "system.body_appearance.v1",
        "[system.defaults.lighting]\ntwilight_deg=1\n",
        {"system": {"defaults": {"lighting": {}}}},
    ),
    ("system.body_rayleigh.v1", "[lighting.rayleigh]\nscale=0\n", {"lighting": {"rayleigh": {}}}),
    (
        "layers.spice_annotations",
        "[layers]\nspice_annotations=[]\n",
        {"layers": {"spice_annotations": []}},
    ),
    ("camera.observer_naif_id", None, {"camera": {"observer_naif_id": None}}),
    ("camera.aim_naif_id", None, {"camera": {"aim_naif_id": None}}),
    (
        "system.body_annotation_style.v1",
        "[system.bodies.moon.annotation]\nmarker_font_size=16\n",
        {"system": {"bodies": {"moon": {"annotation": {}}}}},
    ),
    (
        "system.body_annotation_style.v1",
        "[system.defaults.annotation]\nmarker_font_size=16\n",
        {"system": {"defaults": {"annotation": {}}}},
    ),
    ("camera.observer_norad_id", None, {"camera": {"observer_norad_id": None}}),
    ("camera.aim_norad_id", None, {"camera": {"aim_norad_id": None}}),
    ("camera.norad_catalog", None, {"camera": {"norad_catalog": None}}),
    (
        "system.body_ground_layers.v1",
        "[system.bodies.moon.layers]\nmarkers=[]\n",
        {"system": {"bodies": {"moon": {"layers": {}}}}},
    ),
    (
        "system.body_ground_layers.v1",
        "[system.defaults.layers]\narcs=[]\n",
        {"system": {"defaults": {"layers": {}}}},
    ),
)


class RequirementsTests(unittest.TestCase):
    def test_p2_scalar_capabilities_are_presence_based(self):
        # The launcher must refuse a new explicit key on an older executable
        # rather than parsing or assuming its value is equivalent to omission.
        for table, field in (
            ("camera", "observer_opposite_body"),
            ("camera", "observer_orbital_plane"),
            ("camera", "projection_latitude_deg"),
            ("camera", "center_px"),
            ("camera", "path_relative_to"),
            ("camera", "path_relative_naif_id"),
            ("camera", "path_relative_norad_id"),
            ("camera", "aim_along_path"),
            ("camera", "separation_body"),
            ("camera", "separation_deg"),
            ("camera", "observer_track_mode"),
            ("camera", "observer_track_clamp"),
            ("camera", "grs_longitude_deg"),
            ("layers", "sun_glare_ratio"),
            ("layers", "star_base_magnitude"),
            ("layers", "star_log_step"),
            ("label", "title"),
            ("label", "body"),
            ("label", "altitude"),
            ("label", "utc"),
            ("layers", "sky_markers"),
            ("layers", "arc_spacing_deg"),
            ("layers", "arc_thickness"),
        ):
            feature = f"{table}.{field}"
            with self.subTest(feature=feature):
                for value in (None, False, 0, [], "", "invalid"):
                    document = {table: {field: value}}
                    self.assertEqual(
                        required_scene_features(json.dumps(document).encode(), "scene.json"),
                        (feature,),
                    )
                self.assertEqual(
                    required_scene_features(f"[{table}]\n{field}=false\n".encode(), "scene.toml"),
                    (feature,),
                )
                self.assertEqual(
                    scene_feature_ids(
                        {
                            "scene_features": [feature],
                            "freetype": True,
                            "cspice": {"compiled": True},
                        }
                    ),
                    (feature,),
                )
                self.assertEqual(required_scene_features(b"{}", "scene.json"), ())

    def test_label_controls_require_actual_compiled_freetype(self):
        features = ["maps.quality", *sorted(CONDITIONAL_FREETYPE_FEATURES)]
        for invalid in (None, False, 1, "true", {}, []):
            self.assertEqual(
                scene_feature_ids({"scene_features": features, "freetype": invalid}),
                ("maps.quality",),
            )
        self.assertEqual(
            scene_feature_ids({"scene_features": features, "freetype": True}), tuple(features)
        )

    def test_p2_body_layer_capabilities_are_independent(self):
        for scope in ("system.defaults.layers", "system.bodies.earth.layers"):
            for field, capability in (
                ("grid", "system.body_grid.v1"),
                ("satellites", "system.body_satellites.v1"),
            ):
                with self.subTest(scope=scope, field=field):
                    self.assertEqual(
                        set(
                            required_scene_features(
                                f"[{scope}]\n{field}=[]\n".encode(), "scene.toml"
                            )
                        ),
                        {"system.body_ground_layers.v1", capability},
                    )
                    self.assertEqual(
                        scene_feature_ids({"scene_features": [capability]}), (capability,)
                    )

    def test_exact_document_paths_and_nonsemantic_values(self):
        for feature, toml, document in CASES:
            with self.subTest(feature=feature, document=document):
                self.assertEqual(
                    required_scene_features(json.dumps(document).encode(), "scene.json"), (feature,)
                )
                if toml is not None:
                    self.assertEqual(
                        required_scene_features(toml.encode(), "scene.toml"), (feature,)
                    )
        self.assertEqual(
            required_scene_features(b"[system.bodies.moon]\ncolor_rgb=[1,2,3]\n", "scene.toml"), ()
        )
        self.assertEqual(
            required_scene_features(b"[system.other.maps]\nno_default_map=true\n", "scene.toml"), ()
        )
        self.assertEqual(
            required_scene_features(b'{"camera":{"observer_body":"earth"}}', "scene.json"), ()
        )

    def test_norad_light_time_requires_combination_only(self):
        for field in ("observer_norad_id", "aim_norad_id"):
            camera = {field: 123456, "norad_catalog": "orbit.omm.csv"}
            for light_time in (None, False, True, 1, "true"):
                with self.subTest(field=field, light_time=light_time):
                    result = set(
                        required_scene_features(
                            json.dumps({"camera": {**camera, "light_time": light_time}}).encode(),
                            "scene.json",
                        )
                    )
                    expected = {"camera." + field, "camera.norad_catalog"}
                    if light_time is True:
                        expected.add("camera.norad_light_time.v1")
                    self.assertEqual(result, expected)
        self.assertEqual(
            required_scene_features(b'{"camera":{"light_time":true}}', "scene.json"), ()
        )

    def test_naif_and_annotation_light_time_require_real_combination(self):
        for field in ("observer_naif_id", "aim_naif_id"):
            for light_time in (None, False, True, 1, "true"):
                document = {"camera": {field: -32, "light_time": light_time}}
                expected = {"camera." + field}
                if light_time is True:
                    expected.add("camera.naif_light_time.v1")
                self.assertEqual(
                    set(required_scene_features(json.dumps(document).encode(), "scene.json")),
                    expected,
                )
        for selected in ([], ["annotations/test"], "invalid", None):
            for light_time in (False, True):
                document = {
                    "camera": {"light_time": light_time},
                    "layers": {"spice_annotations": selected},
                }
                expected = {"layers.spice_annotations"}
                if light_time and isinstance(selected, list) and selected:
                    expected.add("layers.spice_annotations.light_time.v1")
                self.assertEqual(
                    set(required_scene_features(json.dumps(document).encode(), "scene.json")),
                    expected,
                )

    def test_numeric_extensions_gate_combinations_not_existing_direct_modes(self):
        for observer, aim in (
            ("observer_naif_id", "aim_norad_id"),
            ("observer_norad_id", "aim_naif_id"),
        ):
            for light in (False, True):
                document = {"camera": {observer: -32, aim: 25544, "light_time": light}}
                requirements = set(
                    required_scene_features(json.dumps(document).encode(), "scene.json")
                )
                expected = {"camera." + observer, "camera." + aim, "camera.numeric_mixed.v1"}
                if light:
                    expected.update(("camera.naif_light_time.v1", "camera.norad_light_time.v1"))
                self.assertEqual(requirements, expected)
        for observer in ("observer_norad_id", "observer_naif_id"):
            for projection in (None, "globe", "rectangular", "orthographic", "mercator"):
                camera = {observer: 12345}
                if projection is not None:
                    camera["projection"] = projection
                requirements = set(
                    required_scene_features(json.dumps({"camera": camera}).encode(), "scene.json")
                )
                expected = {"camera." + observer}
                if projection not in (None, "globe") and not (
                    observer == "observer_naif_id" and projection == "rectangular"
                ):
                    expected.add("camera.numeric_projection.v1")
                self.assertEqual(requirements, expected)

    def test_numeric_path_capability_requires_active_path_and_numeric_provider(self):
        for reference in ("path_relative_naif_id", "path_relative_norad_id"):
            for controls, active in (
                ({}, False),
                ({"north": "path"}, True),
                ({"aim_along_path": True}, True),
                ({"aim_along_path": False}, False),
            ):
                camera = {reference: 25544, **controls}
                expected = {"camera." + reference}
                if "aim_along_path" in camera:
                    expected.add("camera.aim_along_path")
                if active:
                    expected.add("camera.numeric_path.v1")
                self.assertEqual(
                    set(
                        required_scene_features(
                            json.dumps({"camera": camera}).encode(), "scene.json"
                        )
                    ),
                    expected,
                )
        for field in ("observer_naif_id", "observer_norad_id"):
            camera = {field: 25544, "north": "path", "path_relative_to": "earth"}
            self.assertEqual(
                set(required_scene_features(json.dumps({"camera": camera}).encode(), "scene.json")),
                {"camera." + field, "camera.path_relative_to", "camera.numeric_path.v1"},
            )

    def test_rayleigh_nested_fields_require_both_feature_ids(self):
        for path in ("system.defaults.lighting.rayleigh", "system.bodies.moon.lighting.rayleigh"):
            self.assertEqual(
                set(required_scene_features(f"[{path}]\nscale=0\n".encode(), "scene.toml")),
                {"system.body_appearance.v1", "system.body_rayleigh.v1"},
            )

    def test_spice_ids_require_actual_compiled_cspice_machine_fact(self):
        features = ["ephemeris.jpl_file", "system.body_appearance.v1", *CONDITIONAL_SPICE_FEATURES]
        for invalid in (None, {}, {"compiled": False}, {"compiled": 1}, "invalid"):
            self.assertEqual(
                set(scene_feature_ids({"scene_features": features, "cspice": invalid})),
                set(features) - CONDITIONAL_SPICE_FEATURES,
            )
        self.assertEqual(
            set(scene_feature_ids({"scene_features": features, "cspice": {"compiled": True}})),
            set(features),
        )


class SessionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    async def test_freetype_requirement_is_checked_before_review(self):
        scene = (
            DEFAULT_TOML_SOURCE
            + '\n[label]\nfont="font.ttf"\noffset="+5+5"\ncolor_rgb=[1,2,3]\ntitle="Title"\n'
        )
        for compiled in (False, True):
            binary = fake_renderer(self.root, scene_features=["label.title"], freetype=compiled)
            session = SceneSession(self.root / "scene.toml", binary, project_root=self.root)
            try:
                valid, entries = await session.validate(scene)
                self.assertEqual(valid, compiled)
                if not compiled:
                    self.assertIn("label.title", entries[0]["message"])
                    with self.assertRaisesRegex(ValueError, "label.title"):
                        await session.preview(scene)
            finally:
                await session.close()

    async def test_old_refuses_supplied_advanced_paths_and_declared_id_is_independent(self):
        for feature, toml, _ in CASES:
            if toml is None:
                draft = DEFAULT_TOML_SOURCE.replace(
                    "[camera]", "[camera]\n" + feature.rsplit(".", 1)[1] + "=-32"
                )
            else:
                draft = DEFAULT_TOML_SOURCE + "\n" + toml
            for features, compiled in ((None, True), ([feature], False), ([feature], True)):
                with self.subTest(feature=feature, features=features, compiled=compiled):
                    binary = fake_renderer(self.root, scene_features=features, cspice=compiled)
                    session = SceneSession(self.root / "scene.toml", binary, project_root=self.root)
                    try:
                        valid, entries = await session.validate(draft)
                        expected = features is not None and (
                            compiled or feature not in CONDITIONAL_SPICE_FEATURES
                        )
                        self.assertEqual(valid, expected)
                        if expected:
                            self.assertTrue((await session.preview(draft)).path.is_file())
                        else:
                            self.assertIn(feature, entries[0]["message"])
                            with self.assertRaisesRegex(ValueError, feature):
                                await session.preview(draft)
                            with self.assertRaisesRegex(ValueError, feature):
                                await session.export_sequence(
                                    draft,
                                    self.root / "frames",
                                    start="2026-12-05T00:00:00Z",
                                    end="2026-12-05T00:01:00Z",
                                    step=60,
                                )
                            self.assertFalse((self.root / "frames").exists())
                    finally:
                        await session.close()
