"""Advanced requirements are stable IDs, not a second renderer value parser."""

import json
from pathlib import Path
import tempfile
import unittest
from configurator.declarative import DEFAULT_TOML_SOURCE, SceneSession
from configurator.scene_features import required_scene_features, CONDITIONAL_SPICE_FEATURES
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
)


class RequirementsTests(unittest.TestCase):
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
