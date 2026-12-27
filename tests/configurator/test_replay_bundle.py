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


class NativeReplayTests(unittest.TestCase):
    def setUp(self):
        from tests.configurator.support_pack import png

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.project = self.root / "project"
        self.project.mkdir()
        self.scene = "config/replay.scene.toml"
        self.assets = {
            "archives/orbit.txt": b'123456 "" image=sat.png\n',
            "archives/orbit.txt.omm.csv": b"synthetic orbital bytes",
            "images/sat.png": png(),
        }
        source = self.project / self.scene
        source.parent.mkdir()
        source.write_text(
            'schema_version=1\n[camera]\nbody="earth"\nprojection="globe"\n[clock]\nutc="2024-04-08T18:00:00Z"\n[maps]\nsolid_rgb=[0,0,48]\n[layers]\nsatellites=["archives/orbit.txt"]\noptional_markers=["archives/absent.txt"]\n[output]\nwidth=64\nheight=32\n'
        )
        for path, data in self.assets.items():
            target = self.project / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        self.renderer = self.root / "renderer"
        self.output = self.root / "bundle"
        self.make_renderer()

    def make_renderer(self, *, mutate_render=False, installed=False):
        import json
        from tests.configurator.test_native_dependencies import CAPS

        capabilities = {
            **CAPS,
            "scene_features": [*CAPS["scene_features"], "records.satellites.diagnostics.v1"],
        }
        self.renderer.write_text(
            f"#!{sys.executable}\n"
            "import json,sys,hashlib\nfrom pathlib import Path\n"
            "args=sys.argv[1:]\n"
            f"if args==['--capabilities']: print({json.dumps(capabilities)!r}); raise SystemExit(0)\n"
            "root=Path(args[args.index('--project-root')+1])\n"
            "if args[0]=='--scene-dependencies-v1':\n"
            " catalog='archives/orbit.txt.tle' if (root/'archives/orbit.txt.tle').exists() else 'archives/orbit.txt.omm.csv'\n"
            " entries=[]\n"
            " for role,path in [('satellite.selector','archives/orbit.txt'),('satellite.catalog',catalog),('satellite.image','images/sat.png'),('layers.optional_markers','archives/absent.txt')]:\n"
            "  target=root/path; data=target.read_bytes() if target.exists() else None\n"
            "  entry=dict(role=role,scope='project',path=path)\n"
            "  if data is not None and target.resolve().relative_to(root).as_posix()!=path: entry['resolved_path']=target.resolve().relative_to(root).as_posix()\n"
            "  entries.append(dict(entry,sha256=hashlib.sha256(data).hexdigest() if data is not None else None,size=len(data) if data is not None else None))\n"
            + (
                " data=(Path(sys.argv[0]).parent/'installed-stars').read_bytes()\n"
                " entries.append(dict(role='layers.stars',scope='installed',path='stars/BSC',sha256=hashlib.sha256(data).hexdigest(),size=len(data)))\n"
                if installed
                else ""
            )
            + " canonical=json.dumps(entries,ensure_ascii=False,separators=(',',':')).encode()\n"
            " print(json.dumps(dict(schema_version=1,count=len(entries),total_bytes=sum(r['size'] or 0 for r in entries),sha256=hashlib.sha256(canonical).hexdigest(),entries=entries)))\n"
            " raise SystemExit(0)\n"
            "if args[0]=='--validate': print(json.dumps(dict(schema_version=1,valid=True,diagnostics=[]))); raise SystemExit(0)\n"
            "if args[0]=='--scene':\n"
            + (
                " (root/'archives/absent.txt').write_bytes(b'changed')\n"
                if mutate_render
                else " pass\n"
            )
            + " sys.stdout.buffer.write((root/'images/sat.png').read_bytes())\n"
        )
        self.renderer.chmod(0o700)

    def pack(self, assets=None):
        return bundle.pack(
            self.project,
            self.scene,
            list(self.assets) if assets is None else assets,
            self.output,
            renderer=self.renderer,
        )

    def test_native_roundtrip_requires_renderer_and_certifies_each_frame(self):
        from unittest.mock import patch
        from configurator.native_dependencies import Inspector

        self.pack()
        manifest = tomllib.loads((self.output / bundle.MANIFEST).read_text())
        self.assertEqual(manifest["schema_version"], 2)
        self.assertEqual(
            (self.output / self.scene).read_bytes(), (self.project / self.scene).read_bytes()
        )
        for path, data in self.assets.items():
            self.assertEqual((self.output / path).read_bytes(), data)
        self.assertFalse((self.output / "archives/absent.txt").exists())
        with self.assertRaisesRegex(ValueError, "explicit compatible renderer"):
            bundle.verify(self.output)
        self.assertEqual(
            bundle.verify(self.output, renderer=self.renderer), (self.scene, len(self.assets))
        )
        shutil.rmtree(self.project)
        frame = self.root / "frame.png"
        self.assertEqual(
            bundle.render_frame(
                self.output,
                frame,
                renderer=self.renderer,
                frame="2024-04-08T18:00:00Z",
                start="2024-04-08T18:00:00Z",
            ),
            frame,
        )
        seq = self.root / "frames"
        calls = []
        original = Inspector.inventory

        def observe(inspector, *args, **kwargs):
            calls.append(args[0])
            return original(inspector, *args, **kwargs)

        with patch.object(Inspector, "inventory", observe):
            bundle.render_sequence(
                self.output,
                seq,
                renderer=self.renderer,
                start="2024-04-08T18:00:00Z",
                end="2024-04-08T18:01:00Z",
                step="60",
            )
        self.assertEqual(
            set(p.name for p in seq.iterdir()), {"frame-00001.png", "frame-00002.png", "index.tsv"}
        )
        self.assertIn("2\t2024-04-08T18:01:00Z\tframe-00002.png", (seq / "index.tsv").read_text())
        self.assertGreaterEqual(len(calls), 4)
        self.assertFalse(any(p.name.startswith(".xplanet-certified-") for p in self.root.iterdir()))

    def test_native_refuses_omissions_extras_shadow_and_unverified_render(self):
        for assets in (list(self.assets)[1:], [*self.assets, "unused.txt"]):
            with self.assertRaisesRegex(ValueError, "exactly every native present input"):
                self.pack(assets)
            self.assertFalse(self.output.exists())
        self.pack()
        (self.output / "archives/orbit.txt.tle").write_bytes(b"shadow")
        with self.assertRaisesRegex(ValueError, "Unlisted"):
            bundle.verify(self.output, renderer=self.renderer)
        dest = self.root / "no.png"
        with self.assertRaises(ValueError):
            bundle.render_frame(
                self.output,
                dest,
                renderer=self.renderer,
                frame="2024-04-08T18:00:00Z",
                start="2024-04-08T18:00:00Z",
            )
        self.assertFalse(dest.exists())

    def test_native_post_render_change_never_publishes(self):
        self.pack()
        self.make_renderer(mutate_render=True)
        dest = self.root / "no.png"
        with self.assertRaisesRegex(ValueError, "changed"):
            bundle.render_frame(
                self.output,
                dest,
                renderer=self.renderer,
                frame="2024-04-08T18:00:00Z",
                start="2024-04-08T18:00:00Z",
            )
        self.assertFalse(dest.exists())
        seq = self.root / "no-sequence"
        with self.assertRaisesRegex(ValueError, "changed"):
            bundle.render_sequence(
                self.output,
                seq,
                renderer=self.renderer,
                start="2024-04-08T18:00:00Z",
                end="2024-04-08T18:01:00Z",
                step="60",
            )
        self.assertFalse(seq.exists())
        self.assertFalse(any(p.name.startswith(".xplanet-certified-") for p in self.root.iterdir()))
        self.assertFalse((self.output / "archives/absent.txt").exists())

    def test_jpl_role_suffix_and_original_size_limits(self):
        from tests.configurator.test_native_dependencies import report, row
        from configurator.scene_pack import _native_asset_limits

        for suffix in (".200", ".405", ".406", ".bin"):
            value = row("ephemeris.jpl_file", "ephemeris/de" + suffix, b"native fixture")
            value["size"] = 55_900_416
            native = report([value])
            self.assertIn(value["path"], bundle._native_policy(native)[0])
            with self.assertRaisesRegex(ValueError, "size limit"):
                _native_asset_limits(native)
            value["size"] = 199_000_000
            with self.assertRaisesRegex(ValueError, "size limit"):
                bundle._native_policy(report([value]))
            with self.assertRaises(ValueError):
                bundle._asset(value["path"])  # legacy replay never accepts generic binary assets
        with self.assertRaises(ValueError):
            bundle._native_policy(report([row("layers.arcs", "arcs/bogus.405", b"bytes")]))

    def test_rayleigh_table_family_is_explicitly_local_only(self):
        from tests.configurator.test_native_dependencies import report, row
        from configurator.scene_pack import _native_asset_limits

        native = report([row("rayleigh.recipe", "scattering/recipe", b"recipe")])
        for policy in (_native_asset_limits, bundle._native_policy):
            with self.assertRaisesRegex(ValueError, "Rayleigh.*local-only"):
                policy(native)

    def test_native_report_tampering_refused(self):
        self.pack()
        sidecar = self.output / bundle.NATIVE_REPORT
        sidecar.write_bytes(sidecar.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "report SHA-256"):
            bundle.verify(self.output, renderer=self.renderer)

    def test_native_installed_prerequisite_and_contained_alias(self):
        (self.root / "installed-stars").write_bytes(b"star data")
        self.make_renderer(installed=True)
        logical = self.project / "images/sat.png"
        target = self.project / "images/saved-sat.png"
        logical.rename(target)
        logical.symlink_to(target.name)
        self.pack()
        self.assertFalse((self.output / "images/sat.png").is_symlink())
        self.assertEqual((self.output / "images/sat.png").read_bytes(), target.read_bytes())
        self.assertFalse((self.output / "images/saved-sat.png").exists())
        self.assertFalse((self.output / "stars/BSC").exists())
        self.assertEqual(
            bundle.verify(self.output, renderer=self.renderer), (self.scene, len(self.assets))
        )
        (self.root / "installed-stars").write_bytes(b"changed star bytes")
        with self.assertRaisesRegex(ValueError, "installed:stars/BSC"):
            bundle.verify(self.output, renderer=self.renderer)


if __name__ == "__main__":
    unittest.main()
