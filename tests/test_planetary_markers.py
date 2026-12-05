"""Check the optional frozen marker assets without a renderer or network."""

import copy
import runpy
import tomllib
import unittest
from decimal import Decimal
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPT = runpy.run_path(str(REPO / "scripts" / "generate-planetary-markers.py"))
ROOT = REPO / "config" / "planetary-markers"


class StaticPlanetaryMarkers(unittest.TestCase):
    def setUp(self):
        with (ROOT / "catalog.toml").open("rb") as file:
            self.catalog = tomllib.load(file)

    def test_catalog_exactly_regenerates_checked_in_layers(self):
        outputs = SCRIPT["generate"](self.catalog)
        self.assertEqual(len(outputs), 6)
        self.assertEqual(set(outputs), {p.relative_to(ROOT) for p in ROOT.glob("*/*.markers")})
        for path, content in outputs.items():
            with self.subTest(path=path):
                self.assertEqual((ROOT / path).read_bytes(), content)

    def test_preview_loads_only_local_layers_for_its_body(self):
        for body, layers in SCRIPT["PACKS"].items():
            with self.subTest(body=body):
                with (ROOT / body / "preview.scene.toml").open("rb") as file:
                    scene = tomllib.load(file)
                self.assertEqual(scene["target"]["body"], body)
                self.assertEqual(scene["layers"]["markers"], [f"{name}.markers" for name in layers])
                self.assertIn("solid_rgb", scene["maps"])
                self.assertEqual(scene["layers"]["star_frequency"], 0)

    def test_key_longitude_signs(self):
        lon = SCRIPT["native_longitude"]
        for body, direction, value, expected in (
            ("moon", "east", "23.473", "23.473"),
            ("mars", "east", "226.00", "134"),
            ("mars", "east", "77.45", "-77.45"),
            ("titan", "west", "192.32", "-167.68"),
            ("venus", "east", "303", "-57"),
            ("moon", "east", "180", "-180"),
        ):
            with self.subTest(body=body, value=value):
                self.assertEqual(lon(Decimal(value), direction, body), Decimal(expected))

    def test_catalog_refuses_invalid_and_duplicate_rows(self):
        for field, value in (
            ("lat", "90.001"),
            ("lon", "NaN"),
            ("label", 'quote " not representable'),
            ("source", "missing"),
        ):
            with self.subTest(field=field):
                catalog = copy.deepcopy(self.catalog)
                catalog["moon"]["mission-sites"]["rows"][0][field] = value
                with self.assertRaises(ValueError):
                    SCRIPT["generate"](catalog)
        rows = self.catalog["moon"]["mission-sites"]["rows"]
        rows.append(rows[0])
        with self.assertRaisesRegex(ValueError, "duplicate label"):
            SCRIPT["generate"](self.catalog)


if __name__ == "__main__":
    unittest.main()
