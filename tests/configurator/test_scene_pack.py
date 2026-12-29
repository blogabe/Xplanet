"""Authored scene packs are verified, inert, exclusive local data copies."""

import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from configurator import scene_pack
from configurator.exchange import (
    digest,
    encode,
    preview_bytes,
    read_stored_archive,
    write_stored_archive,
)
from configurator.fileio import OwnedFiles
from tests.support import PROJECT
from tests.configurator.support_pack import png

TEXTURE = "maps/stock/day.png"
STARS = "catalogs/example.dat"


class ScenePackTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="scene-pack-test-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.source_dir = self.root / "source"
        self.source_dir.mkdir()
        self.source = self.source_dir / "authored.json"
        self.archive = self.root / "package.zip"
        self.output = self.root / "imported"
        self.provenance = self.root / "approve.json"
        self.document = {
            "schema_version": 1,
            "camera": {"body": "earth", "projection": "globe"},
            "clock": {"utc": "2026-12-05T04:00:00Z"},
            "maps": {"day": TEXTURE},
            "layers": {"stars": STARS, "star_frequency": 0},
            "output": {"width": 128, "height": 96},
        }
        self.texture = preview_bytes(png())
        assets = {TEXTURE: self.texture, STARS: b""}
        for name, data in assets.items():
            target = self.source_dir / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        self.approvals = {
            path: {
                "redistribution_confirmed": True,
                "sha256": digest(payload),
                "source": "Synthetic test asset",
                "license": "CC0-1.0",
            }
            for path, payload in assets.items()
        }
        self._save()

    def _save(self):
        self.source.write_bytes(encode(self.document))
        self.provenance.write_bytes(encode(self.approvals))

    def _export(self):
        return scene_pack.export_pack(self.source, self.archive, provenance=self.provenance)

    def _import(self):
        return scene_pack.import_pack(self.archive, self.output)

    def _stage_leftovers(self):
        return list(self.root.glob(".xplanet-scene-pack-*"))

    def _rogue_pack(self, change):
        self._export()
        data = read_stored_archive(self.archive.read_bytes())
        change(data)
        self.archive.write_bytes(write_stored_archive(data))

    def test_roundtrip_byte_exact_names_provenance_and_permissions(self):
        sentinel = self.source_dir / "private.txt"
        sentinel.write_bytes(b"must-not-be-exported")
        self._export()
        initial = self.archive.read_bytes()
        separate = self.root / "another.zip"
        scene_pack.export_pack(self.source, separate, provenance=self.provenance)
        self.assertEqual(initial, separate.read_bytes())
        self.assertNotIn(b"must-not-be-exported", initial)
        self.assertNotIn(str(self.root).encode(), initial)
        manifest, files = scene_pack.verify_pack(initial)
        self.assertEqual(manifest["version"], 1)
        self.assertEqual(manifest["assets"][TEXTURE]["license"], "CC0-1.0")
        self.assertEqual(manifest["assets"][TEXTURE]["sha256"], digest(self.texture))
        self.assertEqual(set(files), {"scene.json", TEXTURE, STARS})
        self._import()
        for name, payload in files.items():
            file = self.output / name
            self.assertEqual(file.read_bytes(), payload)
            self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((self.output / "maps/stock").stat().st_mode), 0o700)
        meta = json.loads((self.output / scene_pack.RECEIPT).read_bytes())
        self.assertEqual(
            meta, {"activated": False, "archive_sha256": digest(initial), "pack": manifest}
        )
        self.assertEqual(self._stage_leftovers(), [])

    def test_map_quality_roundtrip_both_formats_preserves_assets_and_bytes(self):
        for suffix, version in (("json", 1), ("toml", 2)):
            for quality in ("legacy", "linear"):
                with self.subTest(suffix=suffix, quality=quality):
                    label = f"{suffix}-{quality}"
                    self.source = self.source_dir / f"{label}.{suffix}"
                    self.archive = self.root / f"{label}.zip"
                    self.output = self.root / f"imported-{label}"
                    if suffix == "json":
                        self.document["maps"]["quality"] = quality
                        self._save()
                    else:
                        self.source.write_text(
                            f"# Preserve this comment.\nschema_version = 1\n[maps]\n"
                            f'day = "{TEXTURE}"\nquality = "{quality}"\n'
                            f'[layers]\nstars = "{STARS}"\n[output]\nwidth = 128\nheight = 96\n'
                        )
                    original = self.source.read_bytes()
                    self._export()
                    manifest, files = scene_pack.verify_pack(self.archive.read_bytes())
                    self.assertEqual(manifest["version"], version)
                    self.assertEqual(set(manifest["assets"]), {TEXTURE, STARS})
                    self.assertEqual(files[f"scene.{suffix}"], original)
                    self._import()
                    self.assertEqual((self.output / f"scene.{suffix}").read_bytes(), original)

    def test_pack_preview_requires_exact_renderer_feature_advertisement(self):
        self.document["maps"]["quality"] = "legacy"
        self._save()
        self._export()
        renderer = self.root / "quality-renderer"
        preview = self.root / "quality.png"
        report = {
            "schema_version": 1,
            "version": "2.2.4",
            "profile": "toml-runtime",
            "codecs": ["PNG"],
            "tle_catalog_ids": ["Alpha-5"],
            "freetype": False,
            "cspice": {"compiled": False, "version": None},
            "frame_pipe": 1,
            "authored_frame_worker": 1,
            "display_label_scale": 1,
        }
        for features in ([], ["maps.quality"]):
            renderer.write_text(
                f"#!{sys.executable}\n"
                "from pathlib import Path\nimport sys\n"
                f"if sys.argv[1:] == ['--capabilities']: print({json.dumps({**report, 'scene_features': features})!r}); raise SystemExit(0)\n"
                f"Path(sys.argv[4]).write_bytes((Path(sys.argv[2]).parent / {TEXTURE!r}).read_bytes())\n"
            )
            renderer.chmod(0o700)
            if not features:
                with self.assertRaisesRegex(ValueError, "maps.quality"):
                    scene_pack.preview_pack(self.archive, preview, renderer=renderer)
                self.assertFalse(preview.exists())
            else:
                self.assertEqual(
                    scene_pack.preview_pack(self.archive, preview, renderer=renderer), preview
                )
                self.assertEqual(preview.read_bytes(), self.texture)

    def test_primary_map_preview_negotiates_every_explicit_key(self):
        report = {
            "schema_version": 1,
            "version": "2.2.4",
            "profile": "toml-runtime",
            "codecs": ["PNG"],
            "tle_catalog_ids": ["Alpha-5"],
            "freetype": False,
            "cspice": {"compiled": False, "version": None},
            "frame_pipe": 1,
            "authored_frame_worker": 1,
            "display_label_scale": 1,
        }
        renderer = self.root / "map-renderer"

        def advertised(features):
            machine = dict(report)
            if features is not None:
                machine["scene_features"] = features
            renderer.write_text(
                f"#!{sys.executable}\n"
                "from pathlib import Path\nimport sys\n"
                f"if sys.argv[1:] == ['--capabilities']: print({json.dumps(machine)!r}); raise SystemExit(0)\n"
                f"Path(sys.argv[4]).write_bytes((Path(sys.argv[2]).parent / {TEXTURE!r}).read_bytes())\n"
            )
            renderer.chmod(0o700)

        for field, additional in (
            ("cloud_ssec", {"cloud_ssec": False}),
            ("cloud_ssec", {"cloud_ssec": True, "cloud": TEXTURE}),
            ("bounds_deg", {"bounds_deg": [90, 0, -90, 180]}),
            (
                "bounds_fallback_rgb",
                {"bounds_deg": [90, 0, -90, 180], "bounds_fallback_rgb": [0, 127, 255]},
            ),
        ):
            with self.subTest(field=field, additional=additional):
                self.archive = self.root / f"{field}-{additional.get('cloud_ssec')}.zip"
                self.document["maps"] = {"day": TEXTURE, **additional}
                self._save()
                self._export()
                preview = self.archive.with_suffix(".png")
                ids = [
                    f"maps.{key}"
                    for key in additional
                    if key in ("bounds_deg", "bounds_fallback_rgb", "cloud_ssec")
                ]
                for claims in (None, [key for key in ids if key != f"maps.{field}"]):
                    advertised(claims)
                    with self.assertRaisesRegex(ValueError, f"maps.{field}"):
                        scene_pack.preview_pack(self.archive, preview, renderer=renderer)
                    self.assertFalse(preview.exists())
                advertised(ids)
                self.assertEqual(
                    scene_pack.preview_pack(self.archive, preview, renderer=renderer), preview
                )
                self.assertEqual(preview.read_bytes(), self.texture)
        # Existing numeric tuning paths do not negotiate a new feature.
        self.archive = self.root / "tuning.zip"
        self.document["maps"] = {
            "day": TEXTURE,
            "cloud_threshold": 90,
            "cloud_gamma": 1,
            "bump_scale": 1,
            "bump_shade": 20,
        }
        self._save()
        self._export()
        advertised(None)
        preview = self.root / "tuning.png"
        self.assertEqual(scene_pack.preview_pack(self.archive, preview, renderer=renderer), preview)

    def test_map_quality_refuses_invalid_or_untyped_values(self):
        for invalid in (None, True, 1, 1.0, [], {}, "LINEAR", "other", ""):
            with self.subTest(format="json", quality=invalid):
                self.document["maps"]["quality"] = invalid
                with self.assertRaisesRegex(ValueError, "maps.quality"):
                    scene_pack.scene_assets(encode(self.document), "scene.json")
        for invalid in ("true", "1", "1.0", "[]", "{}", '"LINEAR"', '"other"', '""'):
            with self.subTest(format="toml", quality=invalid):
                source = (
                    f'schema_version = 1\n[maps]\nday = "{TEXTURE}"\nquality = {invalid}\n'
                    "[output]\nwidth = 128\nheight = 96\n"
                )
                with self.assertRaisesRegex(ValueError, "maps.quality"):
                    scene_pack.scene_assets(source.encode(), "scene.toml")

    def test_map_controls_roundtrip_both_formats_preserves_assets_and_bytes(self):
        cloud = "maps/stock/cloud.png"
        (self.source_dir / cloud).write_bytes(self.texture)
        self.approvals[cloud] = dict(self.approvals[TEXTURE])
        for suffix, version in (("json", 1), ("toml", 2)):
            for west, east, cloud_ssec in ((-180, 180, True), (420, 200, False)):
                with self.subTest(suffix=suffix, west=west, east=east, cloud_ssec=cloud_ssec):
                    label = f"{suffix}-{west}"
                    self.source = self.source_dir / f"{label}.{suffix}"
                    self.archive = self.root / f"{label}.zip"
                    self.output = self.root / f"imported-{label}"
                    controls = {
                        "day": TEXTURE,
                        "cloud": cloud,
                        "bounds_deg": [90, west, -90, east],
                        "bounds_fallback_rgb": [0, 127, 255],
                        "cloud_ssec": cloud_ssec,
                        "cloud_threshold": 255,
                        "cloud_gamma": 0.9,
                        "bump_scale": 0.0,
                        "bump_shade": 100,
                    }
                    if suffix == "json":
                        self.document["maps"] = controls
                        self._save()
                    else:
                        self.source.write_text(
                            f"# Retain a regional map and its controls.\nschema_version = 1\n[maps]\n"
                            + "".join(
                                f"{key} = {json.dumps(value)}\n" for key, value in controls.items()
                            )
                            + f'[layers]\nstars = "{STARS}"\n[output]\nwidth = 128\nheight = 96\n'
                        )
                        self.provenance.write_bytes(encode(self.approvals))
                    original = self.source.read_bytes()
                    self._export()
                    manifest, files = scene_pack.verify_pack(self.archive.read_bytes())
                    self.assertEqual(manifest["version"], version)
                    self.assertEqual(set(manifest["assets"]), {TEXTURE, cloud, STARS})
                    self.assertEqual(files[f"scene.{suffix}"], original)
                    self._import()
                    self.assertEqual((self.output / f"scene.{suffix}").read_bytes(), original)
                    self.assertEqual((self.output / cloud).read_bytes(), self.texture)

    def test_map_controls_refuse_invalid_or_untyped_values(self):
        cases = {
            "bounds_deg": (
                None,
                True,
                1,
                [],
                [90, 0, 0],
                [91, 0, 0, 180],
                [90, 0, -91, 180],
                [0, 0, 0, 180],
                [-10, 0, 10, 180],
                [90, 0, 0, 0],
                [90, 0, 0, 361],
                [90, 360, 0, -1],
                [True, 0, 0, 180],
                ["90", 0, 0, 180],
                [90, 10**400, 0, 180],
            ),
            "bounds_fallback_rgb": (
                None,
                True,
                1,
                [],
                [0, 255],
                [0, 1, 2, 3],
                [0, -1, 1],
                [0, 256, 1],
                [0, 1.0, 2],
                [0, True, 2],
                ["0", 1, 2],
            ),
            "cloud_ssec": (None, 0, 1, 1.0, "true", [], {}),
            "cloud_threshold": (None, True, 1.0, -1, 256, "1", [], {}),
            "cloud_gamma": (None, True, 0, -0.5, 1e-310, 100.1, "1", [], {}),
            "bump_scale": (None, True, -0.5, 100.1, "1", [], {}),
            "bump_shade": (None, True, 1.0, -1, 101, "1", [], {}),
        }
        for field, invalid_values in cases.items():
            for value in invalid_values:
                controls = {"day": TEXTURE, "cloud": TEXTURE, "bounds_deg": [90, 0, -90, 180]}
                controls[field] = value
                self.document["maps"] = controls
                with self.subTest(format="json", field=field, value=value):
                    with self.assertRaisesRegex(ValueError, f"maps.{field}"):
                        scene_pack.scene_assets(encode(self.document), "scene.json")
                if value is not None and value != [90, 10**400, 0, 180]:
                    with self.subTest(format="toml", field=field, value=value):
                        source = (
                            "schema_version = 1\n[maps]\n"
                            + "".join(
                                f"{key} = {json.dumps(val)}\n" for key, val in controls.items()
                            )
                            + "[output]\nwidth = 128\nheight = 96\n"
                        )
                        with self.assertRaisesRegex(ValueError, f"maps.{field}"):
                            scene_pack.scene_assets(source.encode(), "scene.toml")

    def test_map_controls_require_relevant_assets_and_bounds(self):
        for controls, field in (
            ({"solid_rgb": [0, 0, 0], "bounds_deg": [90, 0, -90, 180]}, "bounds_deg"),
            ({"day": TEXTURE, "bounds_fallback_rgb": [0, 127, 255]}, "bounds_fallback_rgb"),
            ({"day": TEXTURE, "cloud_ssec": True}, "cloud_ssec"),
            ({"cloud": TEXTURE, "cloud_ssec": True}, "cloud_ssec"),
        ):
            self.document["maps"] = controls
            with self.subTest(field=field, controls=controls):
                with self.assertRaisesRegex(ValueError, f"maps.{field}"):
                    scene_pack.scene_assets(encode(self.document), "scene.json")
                source = (
                    "schema_version = 1\n[maps]\n"
                    + "".join(f"{key} = {json.dumps(val)}\n" for key, val in controls.items())
                    + "[output]\nwidth = 128\nheight = 96\n"
                )
                with self.assertRaisesRegex(ValueError, f"maps.{field}"):
                    scene_pack.scene_assets(source.encode(), "scene.toml")
        self.document["maps"] = {"solid_rgb": [0, 0, 0], "cloud_ssec": False}
        self.assertEqual(scene_pack.scene_assets(encode(self.document)), {STARS})

    def test_importer_shaped_toml_pack_preserves_format_and_references(self):
        self.source = self.source.with_suffix(".scene.toml")
        source = f"""
# Keep this comment and the original formatting.
schema_version = 1
[target]
body = "mars"
magnify = 2.0
[camera]
projection = "globe"
[clock]
utc = "2026-12-05T04:00:00Z"
[maps]
day = "{TEXTURE}"
[layers]
stars = "{STARS}"
markers = []
arcs = []
satellites = []
[system.bodies.earth]
name = "Earth"
color_rgb = [15, 20, 25]
[label]
accent_size_offset = 4
font = "fonts/test.ttf"
offset = "+0-0"
color_rgb = [1, 2, 3]
[output]
width = 128
height = 96
""".encode()
        self.source.write_bytes(source)
        font = self.source_dir / "fonts/test.ttf"
        font.parent.mkdir()
        font.write_bytes(b"synthetic font reference; a render is separate")
        self.approvals["fonts/test.ttf"] = self.approvals[TEXTURE] | {
            "sha256": digest(font.read_bytes())
        }
        self.provenance.write_bytes(encode(self.approvals))
        self._export()
        raw = self.archive.read_bytes()
        manifest, files = scene_pack.verify_pack(raw)
        self.assertEqual(manifest["version"], 2)
        self.assertEqual(files["scene.toml"], source)
        self.assertNotIn("scene.json", files)
        self.assertEqual(set(manifest["assets"]), {TEXTURE, STARS, "fonts/test.ttf"})
        self._import()
        self.assertEqual((self.output / "scene.toml").read_bytes(), source)
        self.assertEqual((self.output / "fonts/test.ttf").read_bytes(), font.read_bytes())

        # Changing version or member alone cannot reinterpret the document.
        archive = read_stored_archive(raw)
        archive[scene_pack.MANIFEST] = encode(manifest | {"version": 1})
        with self.assertRaises(ValueError):
            scene_pack.verify_pack(write_stored_archive(archive))
        archive[scene_pack.MANIFEST] = encode(manifest)
        archive["scene.json"] = archive.pop("scene.toml")
        with self.assertRaises(ValueError):
            scene_pack.verify_pack(write_stored_archive(archive))

        renderer = self.root / "toml-renderer"
        renderer.write_text(
            f"#!{sys.executable}\n"
            "from pathlib import Path\nimport sys\n"
            "scene = Path(sys.argv[2])\n"
            "assert scene.name == 'scene.toml' and '[target]' in scene.read_text()\n"
            f"Path(sys.argv[4]).write_bytes((scene.parent / {TEXTURE!r}).read_bytes())\n"
        )
        renderer.chmod(0o700)
        preview = self.root / "toml-preview.png"
        self.assertEqual(scene_pack.preview_pack(self.archive, preview, renderer=renderer), preview)
        self.assertEqual(preview.read_bytes(), self.texture)

    def test_8k_pack_can_be_shared_but_its_preview_fails_before_rendering(self):
        scene = json.loads(self.source.read_bytes())
        scene["output"] = {"width": 7680, "height": 4320}
        self.source.write_bytes(encode(scene))
        self._export()
        self._import()
        self.assertEqual(json.loads((self.output / "scene.json").read_bytes()), scene)

        target = self.root / "8k-preview.png"
        with (
            patch(
                "configurator.scene_pack.subprocess.run",
                side_effect=AssertionError("oversized pack preview must not start a renderer"),
            ),
            self.assertRaisesRegex(ValueError, "Import the pack and open its scene"),
        ):
            scene_pack.preview_pack(self.archive, target, renderer=sys.executable)
        self.assertFalse(target.exists())

    def test_project_root_export_preserves_checkout_relative_assets_and_refuses_escapes(self):
        config = self.source_dir / "config"
        config.mkdir()
        source = config / "xplanet.toml"
        source.write_text(
            'schema_version = 1\n[target]\nbody = "earth"\n'
            '[clock]\nutc = "2026-12-05T04:00:00Z"\n'
            f'[maps]\nday = "{TEXTURE}"\n[layers]\nstars = "{STARS}"\n'
            "[output]\nwidth = 128\nheight = 96\n"
        )
        with self.assertRaises(FileNotFoundError):
            scene_pack.export_pack(source, self.archive, provenance=self.provenance)
        scene_pack.export_pack(
            source, self.archive, provenance=self.provenance, project_root=self.source_dir
        )
        _, files = scene_pack.verify_pack(self.archive.read_bytes())
        self.assertEqual(files["scene.toml"], source.read_bytes())
        self.assertEqual(files[TEXTURE], self.texture)

        escaped = self.source_dir / "../foreign.toml"
        (self.root / "foreign.toml").write_bytes(source.read_bytes())
        alias = config / "alias.toml"
        alias.symlink_to(self.root / "foreign.toml")
        alternate = self.root / "alternate.zip"
        with self.assertRaisesRegex(ValueError, "inside the explicit project root"):
            scene_pack.export_pack(escaped, alternate, project_root=self.source_dir)
        with self.assertRaises(OSError):
            scene_pack.export_pack(alias, alternate, project_root=self.source_dir)
        self.assertFalse(alternate.exists())

    def test_toml_pack_refuses_untyped_or_unbounded_references(self):
        source = """
schema_version = 1
[target]
body = "earth"
[clock]
utc = "2026-12-05T04:00:00Z"
[maps]
solid_rgb = [1, 2, 3]
[output]
width = 128
height = 96
"""
        for doc in (
            source.replace('utc = "2026-12-05T04:00:00Z"', "utc = 2026-12-05T04:00:00Z"),
            source.replace("[maps]", '[camera]\nbody = "mars"\n[maps]'),
            source.replace("[maps]", '[camera]\nobserver_track = "../private.txt"\n[maps]'),
            source
            + '\n[label]\nfont = "/private/font.ttf"\noffset = "+0+0"\ncolor_rgb = [1, 2, 3]',
            source + '\n[layers]\nmarkers = ["markers/user"]',
            source.replace("width = 128", "width = nan"),
            source.replace('body = "earth"', 'body = "earth"\nbody = "mars"'),
        ):
            with self.subTest(doc=doc), self.assertRaises(ValueError):
                scene_pack.scene_assets(doc.encode(), "scene.toml")

    def _add_palette(self, raw=b"135 206 235 SkyBlue\n"):
        relative = "colors/rgb.txt"
        target = self.source_dir / relative
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(raw)
        self.document["palette"] = relative
        self.approvals[relative] = self.approvals[TEXTURE] | {"sha256": digest(raw)}
        self._save()
        return relative, target

    def test_palette_and_guarded_scene_options_roundtrip_at_member_limit(self):
        relative, _target = self._add_palette()
        self.document["camera"].update(local_solar_time_hours=15.5, north="galactic")
        self.document["lighting"] = {"twilight_deg": 12, "night_shade_percent": 35}
        self.document["layers"].update(
            star_frequency=0.0, grid={"major": 3, "minor": 9, "color": [12, 230, 90]}
        )
        for key in ("night", "cloud", "bump", "specular", "background_image"):
            name = f"maps/stock/{key}.png"
            (self.source_dir / name).write_bytes(self.texture)
            section = "output" if key == "background_image" else "maps"
            self.document[section][key] = name
            self.approvals[name] = self.approvals[TEXTURE]
        self._save()
        self.assertEqual(len(scene_pack.scene_assets(self.source.read_bytes())), 8)
        self._export()
        manifest, files = scene_pack.verify_pack(self.archive.read_bytes())
        self.assertEqual(manifest["assets"][relative]["sha256"], self.approvals[relative]["sha256"])
        self.assertEqual(set(manifest["assets"]), set(self.approvals))
        self.assertEqual(json.loads(files[scene_pack.SCENE]), self.document)
        self._import()
        self.assertEqual((self.output / relative).read_bytes(), b"135 206 235 SkyBlue\n")
        self.assertFalse(json.loads((self.output / scene_pack.RECEIPT).read_bytes())["activated"])

    def test_palette_requires_approval_before_read_and_refuses_unsafe_paths(self):
        relative, target = self._add_palette()
        denied = self.approvals.pop(relative)
        self._save()
        original = scene_pack._approved_bytes

        def no_palette(fd, path, limit):
            if path == relative:
                self.fail("Palette was opened before approval")
            return original(fd, path, limit)

        with patch.object(scene_pack, "_approved_bytes", side_effect=no_palette):
            with self.assertRaisesRegex(ValueError, "Provenance"):
                self._export()
        self.approvals[relative] = denied
        for value in ("../rgb.txt", "/tmp/rgb.txt", "colors/palette.exe", "scene.json/rgb.txt", []):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "portable|collide"):
                self.document["palette"] = value
                self._save()
                self._export()
        self.document["palette"] = relative
        other = self.root / "unapproved.txt"
        other.write_bytes(target.read_bytes())
        target.unlink()
        target.symlink_to(other)
        self._save()
        with self.assertRaises(OSError):
            self._export()
        self.assertFalse(self.archive.exists())

    def test_palette_size_bound_applies_to_both_sides(self):
        exact = b"#" * scene_pack.PALETTE_LIMIT
        relative, target = self._add_palette(exact)
        self._export()
        manifest, verified = scene_pack.verify_pack(self.archive.read_bytes())
        self.assertEqual(len(verified[relative]), scene_pack.PALETTE_LIMIT)
        expanded = exact + b"x"
        files = read_stored_archive(self.archive.read_bytes(), member_limit=scene_pack.LIMIT)
        entry = manifest["assets"][relative]
        entry.update(bytes=len(expanded), sha256=digest(expanded))
        files[entry["member"]] = expanded
        files[scene_pack.MANIFEST] = encode(manifest)
        self.archive.write_bytes(write_stored_archive(files))
        with self.assertRaisesRegex(ValueError, "size limit"):
            self._import()
        self.assertFalse(self.output.exists())
        self.archive.unlink()
        target.write_bytes(expanded)
        self.approvals[relative]["sha256"] = digest(expanded)
        self._save()
        with self.assertRaisesRegex(ValueError, "bounded regular file"):
            self._export()
        self.assertFalse(self.archive.exists())

    def test_new_options_do_not_allow_unrecognized_fields_or_native_layers(self):
        self._add_palette()
        for path, value in (
            (("lighting",), {"twilight_deg": 12, "temperature": 500}),
            (("camera",), {"north": "body", "spacecraft": "ISS"}),
            (("layers",), {"grid": {"major": 91, "minor": 9, "color": [0, 0, 0]}}),
            (("layers",), {"markers": ["observed-quake.markers"]}),
            (("layers",), {"arcs": ["observed-storm.arcs"]}),
            (("layers",), {"satellites": ["layers/norad"]}),
        ):
            with self.subTest(path=path, value=value), self.assertRaises(ValueError):
                doc = self.document | {path[0]: value}
                scene_pack.scene_assets(encode(doc))

    def test_asset_free_scene_needs_no_provenance_file(self):
        self.document["maps"] = {"solid_rgb": [48, 72, 92]}
        self.document.pop("layers")
        self._save()
        scene_pack.export_pack(self.source, self.archive)
        self._import()
        self.assertEqual(
            {p.name for p in self.output.iterdir()}, {"scene.json", scene_pack.RECEIPT}
        )

    def test_exact_approvals_required_before_opening_assets(self):
        extra = self.approvals[TEXTURE] | {"redistribution_confirmed": False}
        for approved in (
            {},
            self.approvals | {"private.txt": extra},
            self.approvals | {TEXTURE: extra},
        ):
            self.provenance.write_bytes(encode(approved))
            read_explicit = scene_pack._approved_bytes

            def deny_assets(fd, relative, limit):
                if relative in (TEXTURE, STARS):
                    self.fail("Asset read occurred before approval")
                return read_explicit(fd, relative, limit)

            with (
                patch.object(scene_pack, "_approved_bytes", side_effect=deny_assets),
                self.assertRaisesRegex(ValueError, "Provenance|approved"),
            ):
                self._export()
            self.assertFalse(self.archive.exists())
        self.assertEqual(self._stage_leftovers(), [])

    def test_wrong_digest_fails_before_destination_write(self):
        (self.source_dir / TEXTURE).write_bytes(b"replaced")
        with self.assertRaisesRegex(ValueError, "since approval"):
            self._export()
        self.assertFalse(self.archive.exists())
        self.assertEqual(self._stage_leftovers(), [])

    def test_path_safety_and_nested_legacy_sources_decline(self):
        for name in (
            "/tmp/a.png",
            "maps/../../a.png",
            "C:/a.png",
            "maps\\a.png",
            "maps/CON.png",
            "maps//a.png",
            "scene.json/a.png",
            "maps/.hidden.png",
            "maps/wrong.sh",
        ):
            with self.subTest(name=name):
                self.document["maps"]["day"] = name
                self._save()
                with self.assertRaises(ValueError):
                    self._export()
        self.document["maps"] = {"day": TEXTURE, "night": "maps/Stock/day.png"}
        self._save()
        with self.assertRaisesRegex(ValueError, "collide"):
            self._export()
        self.document["maps"] = {"day": TEXTURE}
        for field in ("arcs", "satellites", "markers", "optional_markers"):
            self.document["layers"] = {field: ["legacy/file"]}
            self._save()
            expected = (
                "satellite selector and companion" if field == "satellites" else "native marker"
            )
            with self.assertRaisesRegex(ValueError, expected):
                self._export()
        self.assertFalse(self.archive.exists())

    def test_symlinked_nested_path_and_fifo_decline(self):
        asset = self.source_dir / TEXTURE
        asset.unlink()
        foreign = self.root / "foreign.png"
        foreign.write_bytes(self.texture)
        asset.symlink_to(foreign)
        with self.assertRaises(OSError):
            self._export()
        asset.unlink()
        os.mkfifo(asset)
        with self.assertRaisesRegex(ValueError, "regular file"):
            self._export()
        asset.unlink()
        asset.parent.rmdir()
        outside_directory = self.root / "outside"
        outside_directory.mkdir()
        (outside_directory / asset.name).write_bytes(self.texture)
        asset.parent.symlink_to(outside_directory, target_is_directory=True)
        with self.assertRaises(OSError):
            self._export()
        self.assertFalse(self.archive.exists())

    def test_manifest_digest_corruption_does_not_create_import_target(self):
        self._rogue_pack(lambda files: files.update({"asset-01": b"different"}))
        with self.assertRaisesRegex(ValueError, "size|digest"):
            self._import()
        self.assertFalse(self.output.exists())
        self.assertEqual(self._stage_leftovers(), [])

    def test_manifest_asset_size_must_be_exact_integer_before_restore(self):
        self._export()
        original = self.archive.read_bytes()
        files = read_stored_archive(original)
        manifest, verified = scene_pack.verify_pack(original)
        self.assertEqual(verified[STARS], b"")
        self.assertEqual(manifest["assets"][STARS]["bytes"], 0)
        # False equals zero in Python: a wrong type with the right numeric
        # value must still fail, independently of the size-mismatch check.
        for size in (False, 1):
            with self.subTest(size=size):
                changed = json.loads(files[scene_pack.MANIFEST])
                changed["assets"][STARS]["bytes"] = size
                self.archive.write_bytes(
                    write_stored_archive(files | {scene_pack.MANIFEST: encode(changed)})
                )
                with self.assertRaisesRegex(ValueError, "Asset size does not match manifest"):
                    self._import()
                self.assertFalse(self.output.exists())
                self.assertEqual(self._stage_leftovers(), [])

    def test_rehashed_bad_path_archive_refused(self):
        def overwrite(files):
            manifest = json.loads(files[scene_pack.MANIFEST])
            scene = json.loads(files[scene_pack.SCENE])
            scene["maps"]["day"] = "../day.png"
            files[scene_pack.SCENE] = encode(scene)
            manifest["scene"] = {
                "bytes": len(files["scene.json"]),
                "sha256": digest(files["scene.json"]),
            }
            manifest["assets"]["../day.png"] = manifest["assets"].pop(TEXTURE)
            files[scene_pack.MANIFEST] = encode(manifest)

        self._rogue_pack(overwrite)
        with self.assertRaisesRegex(ValueError, "portable relative path"):
            self._import()
        self.assertFalse(self.output.exists())
        self.assertFalse((self.root / "day.png").exists())

    def test_unmanifested_compressed_directory_and_duplicate_members_decline(self):
        self._export()
        files = read_stored_archive(self.archive.read_bytes())
        self.archive.write_bytes(write_stored_archive(files | {"extra": b"not declared"}))
        with self.assertRaisesRegex(ValueError, "Unmanifested"):
            self._import()
        for kind in ("compressed", "directory", "duplicate"):
            data = io.BytesIO()
            with (
                self.subTest(kind=kind),
                zipfile.ZipFile(
                    data,
                    "w",
                    compression=zipfile.ZIP_DEFLATED
                    if kind == "compressed"
                    else zipfile.ZIP_STORED,
                ) as archive,
            ):
                for name, raw in files.items():
                    archive.writestr(name, raw)
                if kind == "directory":
                    archive.writestr("subdir/", b"")
                if kind == "duplicate":
                    with self.assertWarns(UserWarning):
                        archive.writestr(scene_pack.SCENE, files[scene_pack.SCENE])
            self.archive.write_bytes(data.getvalue())
            with self.assertRaises(ValueError):
                self._import()
        self.assertFalse(self.output.exists())

    def test_exclusive_publication_handles_existing_target_and_race(self):
        self.archive.write_bytes(b"original")
        with self.assertRaisesRegex(ValueError, "Nothing was overwritten"):
            self._export()
        self.assertEqual(self.archive.read_bytes(), b"original")
        self.archive.unlink()
        self._export()
        self.output.mkdir()  # Empty directories must not be replaced either.
        identity = self.output.stat().st_ino
        with self.assertRaisesRegex(ValueError, "Nothing was overwritten"):
            self._import()
        self.assertEqual(self.output.stat().st_ino, identity)
        self.output.rmdir()
        exclusive = scene_pack._exclusive_rename

        def raced(src_fd, src, dst_fd, dst):
            self.assertFalse(self.output.exists())  # All files already staged.
            os.mkdir(dst, 0o700, dir_fd=dst_fd)
            return exclusive(src_fd, src, dst_fd, dst)

        with (
            patch.object(scene_pack, "_exclusive_rename", side_effect=raced),
            self.assertRaisesRegex(ValueError, "Nothing was overwritten"),
        ):
            self._import()
        self.assertEqual(list(self.output.iterdir()), [])
        self.assertEqual(self._stage_leftovers(), [])

    def test_failed_private_write_never_exposes_partial_bundle(self):
        self._export()
        write = OwnedFiles.write

        def incomplete(owner, name, data):
            write(owner, name, data[:2])
            self.assertFalse(self.output.exists())
            raise OSError("write interrupted")

        with patch.object(OwnedFiles, "write", incomplete), self.assertRaises(OSError):
            self._import()
        self.assertFalse(self.output.exists())
        self.assertEqual(self._stage_leftovers(), [])

    def test_preview_publishes_only_a_valid_new_png(self):
        self._export()
        renderer = self.root / "renderer"
        renderer.write_text(
            f"#!{sys.executable}\n"
            "from pathlib import Path\nimport sys\n"
            "assert sys.argv[1] == '--scene' and sys.argv[3] == '--output'\n"
            "scene = Path(sys.argv[2])\n"
            f"Path(sys.argv[4]).write_bytes((scene.parent / {TEXTURE!r}).read_bytes())\n"
        )
        renderer.chmod(0o700)
        target = self.root / "new.png"
        self.assertEqual(scene_pack.preview_pack(self.archive, target, renderer=renderer), target)
        self.assertEqual(target.read_bytes(), self.texture)
        with (
            patch.object(scene_pack, "_restore_pack") as restore,
            self.assertRaisesRegex(ValueError, "Destination already exists"),
        ):
            scene_pack.preview_pack(self.archive, target, renderer=renderer)
        restore.assert_not_called()
        self.assertEqual(target.read_bytes(), self.texture)
        renderer.write_text(f"#!{sys.executable}\nraise SystemExit(1)\n")
        absent = self.root / "failed.png"
        with self.assertRaisesRegex(ValueError, "renderer refused"):
            scene_pack.preview_pack(self.archive, absent, renderer=renderer)
        self.assertFalse(absent.exists())

    def test_cli_export_inspect_and_import_are_passive(self):
        def command(*args, check=True):
            return subprocess.run(
                [sys.executable, "-m", "configurator.scene_pack", *args],
                cwd=PROJECT,
                env={**os.environ, "PYTHONPATH": str(PROJECT / "scripts")},
                check=check,
                capture_output=True,
                text=True,
                timeout=10,
            )

        command(
            "--export", self.source, "--destination", self.archive, "--provenance", self.provenance
        )
        before = sorted(self.root.iterdir())
        inspected = command("--inspect", self.archive)
        self.assertEqual(sorted(self.root.iterdir()), before)
        self.assertEqual(json.loads(inspected.stdout)["schema"], scene_pack.SCHEMA)
        command("--import", self.archive, "--destination", self.output)
        self.assertFalse(json.loads((self.output / scene_pack.RECEIPT).read_bytes())["activated"])
