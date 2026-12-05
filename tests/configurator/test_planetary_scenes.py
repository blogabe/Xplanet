from pathlib import Path
import tempfile
import tomllib
import unittest

from configurator.planetary_scenes import (
    FONT_PATH,
    PLANETARY_SCENES,
    preview_project,
    read_planetary_scene,
    verify_preview_font,
)
from configurator.resources import file_identity

ROOT = Path(__file__).resolve().parents[2]


class PlanetarySceneTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.project = self.root / "project"
        self.scene = PLANETARY_SCENES["moon"]
        self.template = self.write(self.project / self.scene.relative_path, b"# sample")
        for asset in self.scene.assets:
            self.write(self.project / asset, b"stock")
        self.package = self.root / "prefix"
        self.renderer = self.write(self.package / "bin/xplanet2", b"executable")
        self.renderer.chmod(0o700)
        self.font = self.package / "share/xplanet" / FONT_PATH

    def write(self, path, content):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_shipped_templates_only_name_their_bundled_assets(self):
        self.assertEqual(set(PLANETARY_SCENES), {"moon", "mars", "titan", "venus"})
        for body, scene in PLANETARY_SCENES.items():
            with self.subTest(body=body):
                _, text = read_planetary_scene(ROOT, body)
                data = tomllib.loads(text)
                self.assertEqual(data["target"], {"body": body})
                self.assertEqual(data["maps"], {"day": scene.assets[0].as_posix()})
                self.assertEqual(
                    data["layers"],
                    {
                        "markers": [asset.as_posix() for asset in scene.assets[1:]],
                        "star_frequency": 0,
                    },
                )
                self.assertEqual(data["camera"]["projection"], "rectangular")
                self.assertEqual(data["lighting"]["night_shade_percent"], 100)
                self.assertTrue(data["clock"]["utc"].endswith("Z"))
                for name in scene.assets:
                    self.assertTrue((ROOT / name).is_file())

    def test_adjacent_font_snapshot_leaves_all_sources_untouched(self):
        self.write(self.font, b"installed font")
        unrelated = self.write(self.project / "config/secret.toml", b"not a gallery input")
        inputs = [
            self.font,
            unrelated,
            self.template,
            *(self.project / p for p in self.scene.assets),
        ]
        stamps = {p: file_identity(p.stat()) for p in inputs}
        with preview_project(self.project, "moon", self.renderer) as (
            scratch,
            anchor,
            source,
            font,
        ):
            self.assertEqual(anchor.parent, scratch)
            self.assertNotEqual(self.project, scratch)
            self.assertEqual(source, "# sample")
            self.assertEqual(
                {p.relative_to(scratch) for p in scratch.rglob("*") if p.is_file()},
                {*self.scene.assets, FONT_PATH},
            )
            self.assertEqual((scratch / FONT_PATH).read_bytes(), b"installed font")
            verify_preview_font(font)
            (scratch / FONT_PATH).write_bytes(b"tampered")
            with self.assertRaisesRegex(ValueError, "font changed"):
                verify_preview_font(font)
        self.assertFalse(scratch.exists())
        self.assertEqual(stamps, {p: file_identity(p.stat()) for p in inputs})
        self.assertFalse((self.project / FONT_PATH).exists())

    def test_unpacked_binary_uses_only_the_project_local_font(self):
        with self.assertRaisesRegex(ValueError, "Preview needs FreeMonoBold.ttf"):
            with preview_project(self.project, "moon", self.renderer):
                self.fail("Rendered with no trusted font")
        self.write(self.project / FONT_PATH, b"local font")
        with preview_project(self.project, "moon", self.renderer) as (scratch, _, _, _):
            self.assertEqual((scratch / FONT_PATH).read_bytes(), b"local font")

    def test_reject_unknown_choices_missing_stock_and_symlink_paths(self):
        self.write(self.font, b"installed font")
        with self.assertRaisesRegex(ValueError, "Choose one"):
            read_planetary_scene(self.project, "../../private")
        self.template.unlink()
        with self.assertRaises(FileNotFoundError):
            read_planetary_scene(self.project, "moon")
        original = self.write(self.root / "external.scene.toml", b"# outside")
        self.template.symlink_to(original)
        with self.assertRaises(OSError):
            read_planetary_scene(self.project, "moon")
        self.template.unlink()
        self.write(self.template, b"# restored")
        map_path = self.project / self.scene.assets[0]
        map_path.unlink()
        map_path.symlink_to(original)
        with self.assertRaisesRegex(ValueError, "must not use symlinks"):
            with preview_project(self.project, "moon", self.renderer):
                self.fail("Accepted a symlinked map")
