"""The local registry indexes only an explicit bounded library, as data."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from configurator import scene_pack, scene_registry as registry
from configurator.exchange import digest, encode, preview_bytes
from tests.support import PROJECT
from tests.configurator.support_pack import png


def scene(*, body="earth", time="2026-12-05T04:00:00Z", maps=None, layers=None):
    document = {
        "schema_version": 1,
        "camera": {"body": body, "projection": "globe"},
        "clock": {"utc": time},
        "maps": maps or {"solid_rgb": [25, 40, 60]},
        "output": {"width": 128, "height": 64},
    }
    if layers is not None:
        document["layers"] = layers
    return encode(document)


class RegistryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.temp = Path(folder.name).resolve()
        self.root = self.temp / "library"
        self.scenes = self.root / "scenes"
        self.packs = self.root / "packs"
        self.scenes.mkdir(parents=True)
        self.packs.mkdir()

    def make_pack(self):
        stage = self.temp / "before-pack"
        (stage / "maps").mkdir(parents=True)
        texture = preview_bytes(png())
        (stage / "maps/day.png").write_bytes(texture)
        authored = stage / "authored.json"
        authored.write_bytes(scene(maps={"day": "maps/day.png"}))
        approvals = stage / "provenance.json"
        approvals.write_bytes(
            encode(
                {
                    "maps/day.png": {
                        "sha256": digest(texture),
                        "source": "Synthetic render fixture",
                        "license": "CC0-1.0",
                        "redistribution_confirmed": True,
                    }
                }
            )
        )
        return scene_pack.export_pack(
            authored, self.packs / "earth.xplanet.zip", provenance=approvals
        )

    def test_end_to_end_index_of_raw_import_and_real_verified_pack(self):
        pack = self.make_pack()
        inside = scene_pack.import_pack(pack, self.scenes / "imported-earth") / "scene.json"
        raw = inside.read_bytes()
        (self.scenes / "other.scene.json").write_bytes(scene(body="mars"))
        result = registry.inspect(self.root)
        self.assertEqual((result["schema"], result["version"]), (registry.SCHEMA, 1))
        self.assertEqual(result["refused"], [])
        rows = {entry["path"]: entry for entry in result["entries"]}
        copied = rows["scenes/imported-earth/scene.json"]
        self.assertEqual(copied["id"], "scene-sha256:" + digest(raw))
        self.assertEqual(copied["provenance"], [])
        packed = rows["packs/earth.xplanet.zip"]
        self.assertEqual(packed["scene_sha256"], copied["scene_sha256"])
        self.assertEqual(packed["id"], "pack-sha256:" + digest(pack.read_bytes()))
        self.assertEqual(packed["validation"], "local-pack-integrity")
        self.assertEqual(packed["provenance"][0]["license"], "CC0-1.0")
        self.assertEqual(packed["provenance"][0]["source"], "Synthetic render fixture")
        self.assertNotIn(str(self.root), json.dumps(result))

    def test_toml_scene_and_toml_pack_share_an_exact_scene_identity(self):
        source = self.scenes / "earth.scene.toml"
        source.write_text(
            "# Preserve the imported source.\nschema_version = 1\n"
            '[target]\nbody = "mars"\n[camera]\nprojection = "globe"\n'
            '[clock]\nutc = "2026-12-05T04:00:00Z"\n'
            "[maps]\nsolid_rgb = [10, 20, 30]\n[output]\nwidth = 128\nheight = 64\n"
        )
        archive = scene_pack.export_pack(source, self.packs / "earth.xplanet.zip")
        inside = scene_pack.import_pack(archive, self.scenes / "imported")
        (inside / "scene.json").mkdir()  # An opposite-format name can be an asset directory.
        result = registry.inspect(self.root)
        self.assertEqual(result["refused"], [])
        self.assertEqual(result["candidate_count"], 3)
        self.assertEqual({entry["body"] for entry in result["entries"]}, {"mars"})
        self.assertEqual(
            {entry["scene_sha256"] for entry in result["entries"]}, {digest(source.read_bytes())}
        )
        self.assertEqual(
            {entry["path"] for entry in result["entries"]},
            {"scenes/earth.scene.toml", "scenes/imported/scene.toml", "packs/earth.xplanet.zip"},
        )

    def test_registry_and_packs_accept_native_8k_and_clockless_authored_scenes(self):
        source = self.scenes / "live.scene.toml"
        source.write_text(
            "schema_version = 1\n[maps]\nsolid_rgb = [10, 20, 30]\n"
            "[output]\nwidth = 7680\nheight = 4320\n"
        )
        archive = scene_pack.export_pack(source, self.packs / "live.xplanet.zip")
        _, files = scene_pack.verify_pack(archive.read_bytes())
        self.assertEqual(files["scene.toml"], source.read_bytes())
        summary = registry.inspect(self.root)
        self.assertEqual(summary["refused"], [])
        self.assertEqual(len(summary["entries"]), 2)
        for entry in summary["entries"]:
            self.assertEqual(entry["dimensions"], [7680, 4320])
            self.assertIsNone(entry["scene_utc"])

    def test_discovery_does_not_read_referenced_assets_receipts_or_neighbors(self):
        (self.root / "outside.scene.json").write_text("private source")
        (self.scenes / "plain.txt").write_text("private neighbor")
        hidden = self.scenes / ".secret.scene.json"
        hidden.write_text("private hidden")
        nested = self.scenes / "import"
        nested.mkdir()
        (nested / "scene.json").write_bytes(
            scene(
                maps={"day": "maps/personal.png"},
                layers={
                    "markers": ["markers/user"],
                    "optional_markers": ["markers/santa"],
                    "arcs": ["arcs/user"],
                },
            )
        )
        (nested / scene_pack.RECEIPT).write_text("private receipt")
        (self.packs / "personal.zip").write_text("private pack with unrecognized name")
        paths = []
        open_counted = scene_pack._approved_bytes

        def watched(folder, name, limit):
            paths.append(name)
            return open_counted(folder, name, limit)

        with patch.object(scene_pack, "_approved_bytes", side_effect=watched):
            result = registry.inspect(self.root)
        self.assertEqual(paths, ["import/scene.json"])
        self.assertEqual(len(result["entries"]), 1)
        entry = result["entries"][0]
        self.assertEqual(entry["asset_count"], 1)
        self.assertEqual(entry["native_reference_counts"]["markers"], 1)
        self.assertEqual(entry["native_reference_counts"]["optional_markers"], 1)
        self.assertEqual(entry["native_reference_counts"]["arcs"], 1)
        self.assertFalse(entry["packable_reference_subset"])
        self.assertNotIn("private", json.dumps(result))

    def test_no_symlink_scope_paths_assets_or_fifos_are_followed(self):
        outside = self.temp / "outside"
        outside.mkdir()
        (outside / "scene.json").write_bytes(scene())
        (outside / "candidate").write_bytes(scene())
        (self.scenes / "alias.scene.json").symlink_to(outside / "candidate")
        (self.scenes / "alias-directory").symlink_to(outside, target_is_directory=True)
        os.mkfifo(self.scenes / "pipe.scene.json")
        rows = registry.inspect(self.root)
        self.assertEqual(rows["entries"], [])
        self.assertEqual(
            rows["refused"],
            [
                {"path": "scenes/alias.scene.json", "reason": "nonregular"},
                {"path": "scenes/pipe.scene.json", "reason": "nonregular"},
            ],
        )
        self.packs.rmdir()
        self.packs.symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "packs/ registry scope"):
            registry.inspect(self.root)
        # A filtered request need not inspect the other scope.
        self.assertEqual(registry.inspect(self.root, kind="scene")["entries"], [])

    def test_budget_and_directory_limits_are_enforced(self):
        a = self.scenes / "a.scene.json"
        b = self.scenes / "b.scene.json"
        a.write_bytes(scene())
        b.write_bytes(scene())
        with patch.object(registry, "MAX_READ_BYTES", a.stat().st_size):
            result = registry.inspect(self.root)
        self.assertEqual([row["path"] for row in result["entries"]], ["scenes/a.scene.json"])
        self.assertEqual(
            result["refused"], [{"path": "scenes/b.scene.json", "reason": "aggregate-read-limit"}]
        )
        with (
            patch.object(registry, "MAX_CANDIDATES", 1),
            self.assertRaisesRegex(ValueError, "many registry candidates"),
        ):
            registry.inspect(self.root)
        with (
            patch.object(registry, "MAX_DIRECTORY_ENTRIES", 1),
            self.assertRaisesRegex(ValueError, "entry limit"),
        ):
            registry.inspect(self.root)

    def test_sort_order_and_kind_filter_are_deterministic(self):
        (self.scenes / "earliest.scene.json").write_bytes(
            scene(body="mars", time="2026-11-15T04:00:00Z")
        )
        (self.scenes / "later.scene.json").write_bytes(
            scene(body="sun", time="2026-12-01T04:00:00Z")
        )
        (self.scenes / "invalid-date.scene.json").write_bytes(scene(time="2026-12-60T04:00:00Z"))
        self.make_pack()
        self.assertEqual(
            [
                row["scene_utc"]
                for row in registry.inspect(self.root, order="time", kind="scene")["entries"]
            ],
            ["2026-11-15T04:00:00Z", "2026-12-01T04:00:00Z", None],
        )
        self.assertEqual(
            [
                row["body"]
                for row in registry.inspect(self.root, order="body", kind="scene")["entries"]
            ],
            ["earth", "mars", "sun"],
        )
        self.assertEqual(registry.inspect(self.root, order="kind")["entries"][0]["kind"], "pack")
        self.assertEqual(len(registry.inspect(self.root, kind="pack")["entries"]), 1)
        self.assertEqual(registry.inspect(self.root), registry.inspect(self.root))

    def test_bad_archive_and_escaping_authored_paths_do_not_hide_healthy_item(self):
        (self.packs / "broken.xplanet.zip").write_text("do not leak my bytes")
        (self.scenes / "escape.scene.json").write_bytes(
            scene(layers={"markers": ["../../keyring"]})
        )
        (self.scenes / "ok.scene.json").write_bytes(scene())
        result = registry.inspect(self.root)
        self.assertEqual([row["path"] for row in result["entries"]], ["scenes/ok.scene.json"])
        self.assertEqual(len(result["refused"]), 2)
        self.assertNotIn("keyring", json.dumps(result))
        self.assertNotIn("leak", json.dumps(result))

    def test_cli_read_only_subprocess(self):
        (self.scenes / "ok.scene.json").write_bytes(scene())
        initial = {
            p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.root.rglob("*") if p.is_file()
        }
        command = subprocess.run(
            [
                sys.executable,
                "-m",
                "configurator.scene_registry",
                "--root",
                self.root,
                "--kind",
                "scene",
                "--sort",
                "name",
            ],
            env={
                **os.environ,
                "PYTHONPATH": str(PROJECT / "scripts"),
                "PYTHONDONTWRITEBYTECODE": "1",
            },
            cwd=PROJECT,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        self.assertEqual(command.stderr, "")
        self.assertEqual(json.loads(command.stdout)["entries"][0]["path"], "scenes/ok.scene.json")
        self.assertEqual(
            initial,
            {
                p: (p.read_bytes(), p.stat().st_mtime_ns)
                for p in self.root.rglob("*")
                if p.is_file()
            },
        )
