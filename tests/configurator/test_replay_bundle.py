"""Offline replay packages preserve authored bytes and refuse unsafe inputs."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest

from configurator import replay_bundle as bundle

SCENE = """schema_version = 1

[clock]
utc = "2024-04-08T18:00:00Z"

[maps]
day = "maps/day.ppm"

[output]
width = 128
height = 64

[[replay.chapters]]
utc = "2024-04-08T18:00:00Z"
label = "First contact"
"""


@unittest.skipUnless(sys.platform == "darwin" or sys.platform.startswith("linux"), "POSIX pack")
class ReplayBundleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.project = self.home / "project"
        self.scene_path = "config/play.scene.toml"
        self.scene = self.project / self.scene_path
        self.asset_path = "maps/day.ppm"
        self.asset = self.project / self.asset_path
        self.output = self.home / "play"
        self.scene.parent.mkdir(parents=True)
        self.asset.parent.mkdir()
        self.scene.write_text(SCENE)
        self.asset.write_bytes(b"P6\n1 1\n255\n\x00\x2c\xff")

    def pack(self, assets=None):
        return bundle.pack(
            self.project,
            self.scene_path,
            [self.asset_path] if assets is None else assets,
            self.output,
        )

    def test_create_move_and_verify_without_source(self):
        self.assertEqual(self.pack(), self.output)
        self.assertEqual((self.output / self.scene_path).read_text(), SCENE)
        record = tomllib.loads((self.output / bundle.MANIFEST).read_text())
        self.assertEqual(record["scene"], self.scene_path)
        self.assertEqual(
            record["files"][1]["sha256"], hashlib.sha256(self.asset.read_bytes()).hexdigest()
        )
        self.assertEqual(record["files"][1]["size"], self.asset.stat().st_size)
        shutil.rmtree(self.project)
        moved = self.output.rename(self.home / "play-moved")
        self.assertEqual(bundle.verify(moved), (self.scene_path, 1))

    def test_cli_writes_deterministic_manifest(self):
        command = [sys.executable, "-m", "configurator.replay_bundle"]
        subprocess.run(
            command
            + [
                "pack",
                "--root",
                str(self.project),
                "--scene",
                self.scene_path,
                "--asset",
                self.asset_path,
                "--output",
                str(self.output),
            ],
            check=True,
            capture_output=True,
        )
        receipt = (self.output / bundle.MANIFEST).read_bytes()
        moved = self.output.rename(self.home / "play-moved")
        self.pack()
        self.assertEqual(receipt, (self.output / bundle.MANIFEST).read_bytes())
        result = subprocess.run(command + ["verify", str(moved)], check=True, capture_output=True)
        self.assertIn(b"1 assets", result.stdout)

    def test_required_input_must_be_declared(self):
        with self.assertRaisesRegex(ValueError, "Declare every referenced input.*maps/day"):
            self.pack([])
        self.assertFalse(self.output.exists())

    def test_does_not_overwrite_even_empty_destination(self):
        self.output.mkdir()
        with self.assertRaisesRegex(ValueError, "Nothing was overwritten"):
            self.pack()
        self.assertEqual(list(self.output.iterdir()), [])
        self.assertEqual(sorted(path.name for path in self.home.iterdir()), ["play", "project"])

    def test_rejects_live_or_nonportable_dependency(self):
        for path in (
            "markers/quake-clusters",
            "arcs/eclipse",
            "images/clouds-4k.jpg",
            "live/data.txt",
            "../outside.ppm",
            "/outside.ppm",
            "C:/maps/day.ppm",
            ".state/clouds.ppm",
            "maps/../file.ppm",
            r"maps\file.ppm",
            "assets/script.py",
            "maps/aux.png",
        ):
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    self.pack([self.asset_path, path])
        self.assertFalse(self.output.exists())

    def test_rejects_path_overlap_even_on_case_sensitive_filesystems(self):
        with self.assertRaisesRegex(ValueError, "collide"):
            self.pack([self.asset_path, "MAPS/other.ppm"])
        self.assertFalse(self.output.exists())

    def test_refuses_symlink_file_and_ancestor(self):
        outside = self.home / "outside"
        self.asset.parent.rename(outside)
        self.asset.parent.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(OSError):
            self.pack()
        self.asset.parent.unlink()
        self.asset.parent.mkdir()
        self.asset.symlink_to(outside / "day.ppm")
        with self.assertRaises(OSError):
            self.pack()
        self.assertFalse(self.output.exists())

    def test_refuses_fifo_without_waiting(self):
        self.asset.unlink()
        os.mkfifo(self.asset)
        with self.assertRaisesRegex(ValueError, "bounded regular file"):
            self.pack()
        self.assertFalse(self.output.exists())

    def test_verifier_rejects_tampered_bytes_and_extras(self):
        self.pack()
        packaged = self.output / self.asset_path
        original = packaged.read_bytes()
        packaged.write_bytes(original[::-1])
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            bundle.verify(self.output)
        packaged.write_bytes(original)
        (self.output / "not-in-manifest.txt").write_text("Extra file")
        with self.assertRaisesRegex(ValueError, "Unlisted"):
            bundle.verify(self.output)

    def test_verifier_refuses_symlinks_and_manifest_traversal(self):
        self.pack()
        packaged = self.output / self.asset_path
        packaged.unlink()
        packaged.symlink_to(self.asset)
        with self.assertRaises(OSError):
            bundle.verify(self.output)
        manifest = self.output / bundle.MANIFEST
        manifest.write_text(manifest.read_text().replace("maps/day.ppm", "../outside.ppm"))
        with self.assertRaisesRegex(ValueError, "Not a portable"):
            bundle.verify(self.output)

    def test_satellite_bundle_refused_even_when_selector_and_companion_declared(self):
        selector = "archives/satellites"
        # Use a portable extension for the selector in replay bundles.
        selector += ".txt"
        self.scene.write_text(SCENE + f'\n[layers]\nsatellites = ["{selector}"]\n')
        (self.project / selector).parent.mkdir()
        (self.project / selector).write_text('25544 "ISS" color=red\n')
        (self.project / (selector + ".tle")).write_bytes(b"synthetic")
        with self.assertRaisesRegex(ValueError, "Offline replay bundle cannot yet bind"):
            self.pack([self.asset_path, selector, selector + ".tle"])
        self.assertFalse(self.output.exists())

    def test_archived_eclipse_layers_keep_their_original_relative_paths(self):
        marker = "archives/2024-04-08/eclipse.markers.txt"
        arc = "archives/2024-04-08/eclipse.arcs.txt"
        self.scene.write_text(SCENE + f'\n[layers]\nmarkers = ["{marker}"]\narcs = ["{arc}"]\n')
        (self.project / marker).parent.mkdir(parents=True)
        (self.project / marker).write_text('1 2 "Archived marker"\n')
        (self.project / arc).write_text("1 2 3 4\n")
        self.pack([self.asset_path, marker, arc])
        self.assertEqual(bundle.verify(self.output), (self.scene_path, 3))


if __name__ == "__main__":
    unittest.main()
