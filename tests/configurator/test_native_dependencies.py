"""Verify report wire format and immutable native-certified pack transactions."""

import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from configurator import scene_pack
from configurator.exchange import digest, encode, read_stored_archive, write_stored_archive
from configurator.native_dependencies import parse_report, validate_report
from tests.configurator.support_pack import png


CAPS = {
    "schema_version": 1,
    "version": "2.2.4",
    "profile": "toml-runtime",
    "codecs": ["PNG"],
    "tle_catalog_ids": ["Alpha-5"],
    "freetype": True,
    "cspice": {"compiled": False, "version": None},
    "frame_pipe": 1,
    "authored_frame_worker": 1,
    "display_label_scale": 1,
    "scene_features": ["dependencies.native.v1"],
}


def row(role, path, data, scope="project", **extra):
    return {
        "role": role,
        "scope": scope,
        "path": path,
        **extra,
        "sha256": digest(data) if data is not None else None,
        "size": len(data) if data is not None else None,
    }


def report(entries):
    entries = [
        {
            key: entry[key]
            for key in ("role", "scope", "path", "resolved_path", "sha256", "size")
            if key in entry
        }
        | {
            key: value
            for key, value in entry.items()
            if key not in ("role", "scope", "path", "resolved_path", "sha256", "size")
        }
        for entry in entries
    ]
    data = json.dumps(entries, ensure_ascii=False, separators=(",", ":")).encode()
    return {
        "schema_version": 1,
        "count": len(entries),
        "total_bytes": sum((r["size"] or 0) for r in entries),
        "sha256": hashlib.sha256(data).hexdigest(),
        "entries": entries,
    }


class ReportTests(unittest.TestCase):
    def test_digest_field_order_and_duplicate_path_roles(self):
        rows = [
            row("maps.day", "images/café.png", b"one"),
            row("maps.night", "images/café.png", b"one"),
            row("maps.cloud", "images/cloud.png", None),
        ]
        valid = report(rows)
        self.assertEqual(validate_report(json.loads(encode(valid))), valid)
        self.assertEqual(parse_report(encode(valid)), valid)
        self.assertEqual(valid["total_bytes"], 6)
        for field in ("count", "total_bytes", "sha256", "schema_version"):
            malformed = copy.deepcopy(valid)
            malformed[field] = False if field != "sha256" else "0" * 64
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_report(malformed)
        for replacement in (
            row("maps.day", "../private.png", b"one"),
            row("maps.day", "images/café.png", b"two"),
            row("maps.day", "images/café.png", b"one"),
            {**rows[1], "size": True},
            {**rows[1], "sha256": None},
            {**rows[1], "scope": "external"},
            {**rows[1], "unexpected": True},
        ):
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                validate_report(report([rows[0], replacement]))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            parse_report(b'{"schema_version":1,"schema_version":1}')
        with self.assertRaisesRegex(ValueError, "byte limit"):
            parse_report(b" " * (2 * 1024 * 1024 + 4097))

    def test_installed_prerequisites_are_bound_not_copied(self):
        installed = [
            row("satellite.font", "fonts/a.ttf", b"font", scope="installed"),
            row("layers.stars", "stars/BSC", b"stars", scope="installed"),
            row("palette", "rgb.txt", b"palette", scope="installed"),
        ]
        self.assertEqual(scene_pack._native_asset_limits(report(installed)), ({}, {}))

    def test_unknown_installed_role_and_type_refused_by_portable_policy(self):
        for entry in (
            row("maps.day", "arbitrary/earth.png", b"day", scope="installed"),
            row("layers.stars", "stars/unsafe.txt", b"stars", scope="installed"),
            row("satellite.font", "arbitrary/a.ttf", b"font", scope="installed"),
            row("unknown.role", "data.txt", b"one"),
            row("satellite.catalog", "data.csv", b"one"),
            row("satellite.image", "text.sh", b"one"),
        ):
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                scene_pack._native_asset_limits(report([entry]))


class NativePackTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.project = self.root / "project"
        self.project.mkdir()
        self.assets = {
            "satellites/iss": b'123456 "Synthetic" image=sat.png font=test.ttf\n',
            "satellites/iss.omm.csv": b"synthetic orbital bytes",
            "images/sat.png": png(),
            "fonts/test.ttf": b"synthetic font bytes",
        }
        for path, data in self.assets.items():
            dest = self.project / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        self.approvals = {
            path: {
                "redistribution_confirmed": True,
                "sha256": digest(data),
                "source": "synthetic",
                "license": "CC0-1.0",
            }
            for path, data in self.assets.items()
        }
        self.provenance = self.root / "approve.json"
        self.provenance.write_bytes(encode(self.approvals))
        self.renderer = self.root / "stub-renderer"
        self.source = self.project / "scene.toml"
        self.source.write_text(
            'schema_version=1\n[maps]\nsolid_rgb=[0,0,48]\n[layers]\nsatellites=["satellites/iss"]\n[output]\nwidth=64\nheight=32\n'
        )
        self.archive = self.root / "pack.zip"
        self._renderer()

    def _renderer(self, capabilities=CAPS, mutation="", extra_entries=(), installed_entries=()):
        # A fixed fixture contract stub, not a second satellite record parser.
        # It resolves the one fixture's chosen companion; actual values and
        # nested asset enumeration are independently tested with the renderer.
        self.renderer.write_text(
            f"#!{sys.executable}\n"
            "import json, sys, hashlib\nfrom pathlib import Path\n"
            "args=sys.argv[1:]\n"
            f"if args==['--capabilities']: print({json.dumps(capabilities)!r}); raise SystemExit(0)\n"
            "if args[0]=='--scene-dependencies-v1':\n"
            " scene=Path(args[args.index('--scene')+1]); root=Path(args[args.index('--project-root')+1])\n"
            f" {mutation or 'pass'}\n"
            " catalog='satellites/iss.tle' if (root/'satellites/iss.tle').exists() else 'satellites/iss.omm.csv'\n"
            " entries=[]\n"
            f" for role,path in [('satellite.selector','satellites/iss'),('satellite.catalog',catalog),('satellite.image','images/sat.png'),('satellite.font','fonts/test.ttf')] + {list(extra_entries)!r}:\n"
            "  data=(root/path).read_bytes()\n"
            "  entry=dict(role=role,scope='project',path=path)\n"
            "  resolved=(root/path).resolve().relative_to(root).as_posix()\n"
            "  if resolved!=path: entry['resolved_path']=resolved\n"
            "  entries.append(dict(entry,sha256=hashlib.sha256(data).hexdigest(),size=len(data)))\n"
            f" for role,path in {list(installed_entries)!r}:\n"
            "  data=(Path(sys.argv[0]).parent/'installed'/path).read_bytes()\n"
            "  entries.append(dict(role=role,scope='installed',path=path,sha256=hashlib.sha256(data).hexdigest(),size=len(data)))\n"
            " canonical=json.dumps(entries,ensure_ascii=False,separators=(',',':')).encode()\n"
            " print(json.dumps(dict(schema_version=1,count=len(entries),total_bytes=sum(r['size'] for r in entries),sha256=hashlib.sha256(canonical).hexdigest(),entries=entries)))\n"
            " raise SystemExit(0)\n"
            "if args[0]=='--validate': print(json.dumps(dict(schema_version=1,valid=True,diagnostics=[]))); raise SystemExit(0)\n"
            "if args[0]=='--scene':\n"
            " scene=Path(args[args.index('--scene')+1]); out=Path(args[args.index('--output')+1])\n"
            " out.write_bytes((scene.parent/'images/sat.png').read_bytes())\n"
        )
        self.renderer.chmod(0o700)

    def _export(self):
        return scene_pack.export_pack(
            self.source, self.archive, provenance=self.provenance, renderer=self.renderer
        )

    def test_native_roundtrip_and_renderer_required_both_formats(self):
        for suffix, version in (("toml", 4), ("json", 3)):
            with self.subTest(suffix=suffix):
                if suffix == "json":
                    self.source = self.project / "scene.json"
                    self.source.write_text(
                        json.dumps(
                            {
                                "schema_version": 1,
                                "maps": {"solid_rgb": [0, 0, 48]},
                                "layers": {"satellites": ["satellites/iss"]},
                                "output": {"width": 64, "height": 32},
                            }
                        )
                    )
                self.archive = self.root / f"{suffix}.zip"
                self._export()
                m, files = scene_pack.verify_pack(self.archive.read_bytes())
                self.assertEqual(m["version"], version)
                self.assertEqual(set(m["assets"]), set(self.assets))
                self.assertEqual(m["dependencies"]["count"], 4)
                self.assertEqual(files[f"scene.{suffix}"], self.source.read_bytes())
                with self.assertRaisesRegex(ValueError, "explicit compatible renderer"):
                    scene_pack.import_pack(self.archive, self.root / "absent")
                self.assertFalse((self.root / "absent").exists())
                restored = self.root / f"import-{suffix}"
                scene_pack.import_pack(self.archive, restored, renderer=self.renderer)
                for path, data in self.assets.items():
                    self.assertEqual((restored / path).read_bytes(), data)
                self.assertEqual(
                    (restored / f"scene.{suffix}").read_bytes(), self.source.read_bytes()
                )
                output = self.root / f"preview-{suffix}.png"
                scene_pack.preview_pack(self.archive, output, renderer=self.renderer)
                self.assertTrue(output.is_file())

    def test_registry_inspects_native_pack_as_integrity_only_without_execution(self):
        from configurator import scene_registry

        self._export()
        result = scene_registry._entry("packs/native.xplanet.zip", self.archive.read_bytes())
        self.assertEqual(result["asset_count"], len(self.assets))
        self.assertEqual(result["validation"], "local-pack-integrity")
        self.assertFalse(result["packable_reference_subset"])
        self.assertEqual(result["native_reference_counts"]["satellites"], 1)

    def test_installed_pack_prerequisites_are_not_copied_and_changed_bytes_refuse(self):
        files = {"stars/BSC": b"stars", "fonts/FreeMonoBold.ttf": b"font", "rgb.txt": b"palette"}
        for path, data in files.items():
            destination = self.root / "installed" / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
        self._renderer(
            installed_entries=[
                ("layers.stars", "stars/BSC"),
                ("system.default_font", "fonts/FreeMonoBold.ttf"),
                ("palette", "rgb.txt"),
            ]
        )
        self._export()
        m, staged = scene_pack.verify_pack(self.archive.read_bytes())
        self.assertEqual(set(m["assets"]), set(self.assets))
        self.assertEqual(
            {row["path"] for row in m["dependencies"]["entries"] if row["scope"] == "installed"},
            set(files),
        )
        self.assertTrue(set(files).isdisjoint(staged))
        restored = self.root / "installed-restore"
        scene_pack.import_pack(self.archive, restored, renderer=self.renderer)
        self.assertFalse((restored / "stars/BSC").exists())
        (self.root / "installed/stars/BSC").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "installed:stars/BSC"):
            scene_pack.import_pack(
                self.archive, self.root / "changed-install", renderer=self.renderer
            )
        self.assertFalse((self.root / "changed-install").exists())

    def test_native_many_small_files_remain_bounded_and_roundtrip(self):
        extra = []
        for i in range(25):
            relative = f"markers/extra-{i}.txt"
            path = self.project / relative
            path.parent.mkdir(exist_ok=True)
            data = b"1 2\n"
            path.write_bytes(data)
            self.approvals[relative] = {
                "redistribution_confirmed": True,
                "sha256": digest(data),
                "source": "synthetic",
                "license": "CC0-1.0",
            }
            extra.append(("layers.markers", relative))
        self.provenance.write_bytes(encode(self.approvals))
        self._renderer(extra_entries=extra)
        self._export()
        m, _ = scene_pack.verify_pack(self.archive.read_bytes())
        self.assertEqual(len(m["assets"]), 29)
        scene_pack.import_pack(self.archive, self.root / "many", renderer=self.renderer)
        with self.assertRaisesRegex(ValueError, "asset limit"):
            scene_pack._native_asset_limits(
                report(
                    [
                        row("layers.markers", f"markers/{i}.txt", b"x")
                        for i in range(scene_pack.MAX_NATIVE_ASSETS + 1)
                    ]
                )
            )

    def test_contained_alias_copies_bytes_not_link(self):
        logical = self.project / "images/sat.png"
        target = self.project / "images/archived-sat.png"
        logical.rename(target)
        logical.symlink_to(target.name)
        self._export()
        m, staged = scene_pack.verify_pack(self.archive.read_bytes())
        self.assertEqual(staged["images/sat.png"], target.read_bytes())
        self.assertNotIn("images/archived-sat.png", staged)
        self.assertTrue(all("resolved_path" not in row for row in m["dependencies"]["entries"]))
        restored = self.root / "linked-restore"
        scene_pack.import_pack(self.archive, restored, renderer=self.renderer)
        self.assertFalse((restored / "images/sat.png").is_symlink())
        self.assertEqual((restored / "images/sat.png").read_bytes(), target.read_bytes())

    def test_old_renderer_refuses_native_packs_but_legacy_remains_inert(self):
        self._export()
        self._renderer(capabilities={**CAPS, "scene_features": []})
        with self.assertRaisesRegex(ValueError, "dependencies.native.v1"):
            scene_pack.import_pack(self.archive, self.root / "old-import", renderer=self.renderer)
        with self.assertRaisesRegex(ValueError, "dependencies.native.v1"):
            scene_pack.preview_pack(self.archive, self.root / "old.png", renderer=self.renderer)
        self.assertFalse((self.root / "old-import").exists())
        self.assertFalse((self.root / "old.png").exists())
        with self.assertRaisesRegex(ValueError, "satellite selector"):
            scene_pack.export_pack(
                self.source, self.root / "legacy.zip", provenance=self.provenance
            )

    def test_native_v1_only_cannot_certify_recognized_v2_syntax(self):
        selector = self.project / "satellites/iss"
        selector.write_bytes(
            b"{Synthetic # title} 123456 image=sat.png font=test.ttf circle=0 arc_thickness=2\n"
        )
        self.approvals["satellites/iss"]["sha256"] = digest(selector.read_bytes())
        self.provenance.write_bytes(encode(self.approvals))
        from configurator.satellite_record_requirements import CAPABILITY, SATELLITES_V2

        v1 = {**CAPS, "scene_features": [*CAPS["scene_features"], CAPABILITY]}
        self._renderer(capabilities=v1)
        with self.assertRaisesRegex(ValueError, SATELLITES_V2):
            self._export()
        self.assertFalse(self.archive.exists())
        self._renderer(
            capabilities={**v1, "scene_features": [*v1["scene_features"], SATELLITES_V2]}
        )
        self._export()
        self._renderer(capabilities=v1)
        for mode, name in (
            (scene_pack.import_pack, "v1-import"),
            (scene_pack.preview_pack, "v1.png"),
        ):
            dest = self.root / name
            with self.assertRaisesRegex(ValueError, SATELLITES_V2):
                mode(self.archive, dest, renderer=self.renderer)
            self.assertFalse(dest.exists())

    def test_native_v2_marker_requires_separate_marker_id_before_pack_certification(self):
        from configurator.satellite_record_requirements import (
            CAPABILITY,
            SATELLITES_V2,
            ARCS_V2,
            MARKERS_V2,
        )

        path = self.project / "markers/test"
        path.parent.mkdir()
        path.write_bytes(b"{} 1 radius=1 2 lang=fr\n")
        self.source.write_text(
            self.source.read_text().replace("[layers]", '[layers]\nmarkers=["markers/test"]')
        )
        self.approvals["markers/test"] = dict(
            self.approvals["satellites/iss"], sha256=digest(path.read_bytes())
        )
        self.provenance.write_bytes(encode(self.approvals))
        earlier = {
            **CAPS,
            "scene_features": [*CAPS["scene_features"], CAPABILITY, SATELLITES_V2, ARCS_V2],
        }
        extra = [("layers.markers", "markers/test")]
        self._renderer(capabilities=earlier, extra_entries=extra)
        with self.assertRaisesRegex(ValueError, MARKERS_V2):
            self._export()
        self.assertFalse(self.archive.exists())
        self._renderer(
            capabilities={**earlier, "scene_features": [*earlier["scene_features"], MARKERS_V2]},
            extra_entries=extra,
        )
        self._export()
        self._renderer(capabilities=earlier, extra_entries=extra)
        for mode, name in (
            (scene_pack.import_pack, "v1-marker"),
            (scene_pack.preview_pack, "v1-marker.png"),
        ):
            dest = self.root / name
            with self.assertRaisesRegex(ValueError, MARKERS_V2):
                mode(self.archive, dest, renderer=self.renderer)
            self.assertFalse(dest.exists())

    def test_native_named_body_pack_requires_its_own_capability(self):
        from configurator.satellite_record_requirements import (
            CAPABILITY,
            SATELLITES_V2,
            ARCS_V2,
            MARKERS_V2,
            MARKER_BODY_POSITION,
        )

        path = self.project / "markers/test"
        path.parent.mkdir()
        path.write_bytes(b"position=Sun {}\n")
        self.source.write_text(
            self.source.read_text().replace("[layers]", '[layers]\nmarkers=["markers/test"]')
        )
        self.approvals["markers/test"] = dict(
            self.approvals["satellites/iss"], sha256=digest(path.read_bytes())
        )
        self.provenance.write_bytes(encode(self.approvals))
        earlier = {
            **CAPS,
            "scene_features": [
                *CAPS["scene_features"],
                CAPABILITY,
                SATELLITES_V2,
                ARCS_V2,
                MARKERS_V2,
            ],
        }
        extra = [("layers.markers", "markers/test")]
        self._renderer(capabilities=earlier, extra_entries=extra)
        with self.assertRaisesRegex(ValueError, MARKER_BODY_POSITION):
            self._export()
        self.assertFalse(self.archive.exists())
        self._renderer(
            capabilities={
                **earlier,
                "scene_features": [*earlier["scene_features"], MARKER_BODY_POSITION],
            },
            extra_entries=extra,
        )
        self._export()
        self._renderer(capabilities=earlier, extra_entries=extra)
        for mode, name in (
            (scene_pack.import_pack, "old-body"),
            (scene_pack.preview_pack, "old-body.png"),
        ):
            destination = self.root / name
            with self.assertRaisesRegex(ValueError, MARKER_BODY_POSITION):
                mode(self.archive, destination, renderer=self.renderer)
            self.assertFalse(destination.exists())

    def test_native_inspector_requires_explicit_advanced_ids_before_dependency_command(self):
        baseline = self.source.read_text()
        for feature, extra in (
            ("ephemeris.jpl_file", '[ephemeris]\njpl_file="ephemeris/de405.405"\n'),
            ("system.body_appearance.v1", "[system.bodies.moon.maps]\nno_default_map=true\n"),
            ("layers.spice_annotations", None),
        ):
            if extra is None:
                self.source.write_text(
                    baseline.replace("[layers]", "[layers]\nspice_annotations=[]")
                )
            else:
                self.source.write_text(baseline + "\n" + extra)
            self._renderer(mutation="scene.write_bytes(scene.read_bytes()+b'\\n')")
            original = self.source.read_bytes()
            with self.assertRaisesRegex(ValueError, feature):
                self._export()
            self.assertEqual(self.source.read_bytes(), original)
            self.assertFalse(self.archive.exists())

    def test_camera_and_scoped_ground_records_exact_native_roles(self):
        entries = [
            row("camera.norad_catalog", "orbits/iss.omm.csv", b"bytes"),
            row("system.moon.layers.markers", "markers/moon", b"bytes"),
            row("system.earth.layers.arcs", "arcs/earth.txt", b"bytes"),
            row("layers.sky_markers", "markers/sky.txt", b"bytes"),
        ]
        allowed, _ = scene_pack._native_asset_limits(report(entries))
        self.assertEqual(set(allowed), {entry["path"] for entry in entries})
        for role, path in (
            ("camera.norad_catalog", "orbits/iss.csv"),
            ("system.moon.layers.markers", "markers/sneaky.exe"),
            ("system.moon.layers.satellites", "satellites/moon"),
        ):
            with self.subTest(role=role, path=path), self.assertRaises(ValueError):
                scene_pack._native_asset_limits(report([row(role, path, b"bytes")]))

    def test_body_annotation_explicit_font_roles(self):
        entries = [
            row("system.moon.annotation.marker_font", "fonts/moon.ttf", b"bytes"),
            row("system.defaults.annotation.marker_font", "fonts/default.otf", b"bytes"),
            row("system.default_font", "fonts/label.ttf", b"bytes"),
        ]
        allowed, _ = scene_pack._native_asset_limits(report(entries))
        self.assertEqual(set(allowed), {entry["path"] for entry in entries})
        with self.assertRaises(ValueError):
            scene_pack._native_asset_limits(
                report([row("system.moon.annotation.marker_font", "fonts/fake.bin", b"bytes")])
            )

    def test_advanced_native_role_whitelist_uses_actual_bound_references(self):
        entries = [
            row("maps.implicit_day", "earth.jpg", b"map"),
            row("layers.spice_annotations", "annotations/voyager.txt", b"record"),
            row("spice_annotation.image", "images/craft.png", b"image"),
            row("spice_annotation.font", "fonts/text.ttf", b"font"),
            row("spice.kernels", "kernels/test.bsp", b"synthetic"),
        ]
        allowed, _ = scene_pack._native_asset_limits(report(entries))
        self.assertEqual(set(allowed), {r["path"] for r in entries})
        for role, path in (
            ("spice_annotation.image", "images/executable.sh"),
            ("spice_annotation.font", "fonts/a.bin"),
            ("layers.spice_annotations", "annotations/a.py"),
        ):
            with self.assertRaises(ValueError):
                scene_pack._native_asset_limits(report([row(role, path, b"bytes")]))

    def test_active_rayleigh_tables_are_local_only_at_existing_pack_limits(self):
        with self.assertRaisesRegex(ValueError, "Rayleigh.*local-only"):
            scene_pack._native_asset_limits(
                report([row("rayleigh.recipe", "scattering/recipe", b"recipe")])
            )

    def test_exact_approval_missing_extra_and_asset_replacement(self):
        for change in ("missing", "extra", "replace"):
            approvals = dict(self.approvals)
            if change == "missing":
                del approvals["fonts/test.ttf"]
            elif change == "extra":
                approvals["satellites/iss.tle"] = dict(approvals["satellites/iss"])
            else:
                (self.project / "satellites/iss.omm.csv").write_bytes(b"changed")
            self.provenance.write_bytes(encode(approvals))
            with self.subTest(change=change), self.assertRaises(ValueError):
                self._export()
            self.assertFalse(self.archive.exists())

    def test_source_and_companion_races_refuse_before_publication(self):
        self._renderer(mutation="scene.write_bytes(scene.read_bytes()+b'\\n')")
        with self.assertRaisesRegex(ValueError, "source changed"):
            self._export()
        self.assertFalse(self.archive.exists())
        self._renderer()
        original = scene_pack._approved_bytes

        def racing(root, path, limit):
            data = original(root, path, limit)
            if path == "satellites/iss.omm.csv":
                (self.project / "satellites/iss.tle").write_bytes(b"shadow companion")
            return data

        with patch.object(scene_pack, "_approved_bytes", side_effect=racing):
            with self.assertRaisesRegex(ValueError, "inventory changed"):
                self._export()
        self.assertFalse(self.archive.exists())

    def test_forged_consistent_manifest_omitting_dependency_is_not_certified(self):
        self._export()
        raw = read_stored_archive(self.archive.read_bytes())
        m = json.loads(raw.pop(scene_pack.MANIFEST))
        for omitted in ("satellites/iss.omm.csv", "images/sat.png", "fonts/test.ttf"):
            with self.subTest(omitted=omitted):
                manifest = copy.deepcopy(m)
                members = {
                    path: raw[entry["member"]]
                    for path, entry in manifest["assets"].items()
                    if path != omitted
                }
                del manifest["assets"][omitted]
                manifest["dependencies"] = report(
                    [r for r in manifest["dependencies"]["entries"] if r["path"] != omitted]
                )
                packed = {scene_pack.TOML_SCENE: raw[scene_pack.TOML_SCENE]}
                for i, path in enumerate(sorted(members)):
                    member = f"asset-{i:02}"
                    packed[member] = members[path]
                    manifest["assets"][path]["member"] = member
                packed[scene_pack.MANIFEST] = encode(manifest)
                forged = self.root / "forged.zip"
                forged.write_bytes(write_stored_archive(packed))
                # Integrity alone intentionally does not certify completeness.
                scene_pack.verify_pack(forged.read_bytes())
                with self.assertRaisesRegex(ValueError, "Native dependency inspection refused"):
                    scene_pack.import_pack(forged, self.root / "bad-import", renderer=self.renderer)
                self.assertFalse((self.root / "bad-import").exists())

    def test_forged_shadow_companion_is_not_certified(self):
        self._export()
        raw = read_stored_archive(self.archive.read_bytes())
        m = json.loads(raw.pop(scene_pack.MANIFEST))
        path = "satellites/iss.tle"
        shadow = b"unexpected higher-priority companion"
        m["dependencies"] = report(
            m["dependencies"]["entries"] + [row("satellite.catalog", path, shadow)]
        )
        members = {p: raw[entry["member"]] for p, entry in m["assets"].items()}
        members[path] = shadow
        m["assets"][path] = {
            "redistribution_confirmed": True,
            "source": "synthetic",
            "license": "CC0-1.0",
            "bytes": len(shadow),
            "sha256": digest(shadow),
        }
        packed = {scene_pack.TOML_SCENE: raw[scene_pack.TOML_SCENE]}
        for i, p in enumerate(sorted(members)):
            member = f"asset-{i:02}"
            packed[member] = members[p]
            m["assets"][p]["member"] = member
        packed[scene_pack.MANIFEST] = encode(m)
        forged = self.root / "shadow.zip"
        forged.write_bytes(write_stored_archive(packed))
        scene_pack.verify_pack(forged.read_bytes())
        with self.assertRaisesRegex(ValueError, "inventory changed"):
            scene_pack.import_pack(forged, self.root / "shadow-import", renderer=self.renderer)
        self.assertFalse((self.root / "shadow-import").exists())

    def test_linked_asset_refused_without_copying(self):
        asset = self.project / "fonts/test.ttf"
        external = self.root / "outside.ttf"
        external.write_bytes(asset.read_bytes())
        asset.unlink()
        asset.symlink_to(external)
        with self.assertRaisesRegex(ValueError, "Native dependency inspection refused"):
            self._export()
        self.assertFalse(self.archive.exists())

    def test_preview_post_render_dependency_change_refuses_output(self):
        self._export()
        script = self.renderer.read_text()
        self.renderer.write_text(
            script.replace(
                "out.write_bytes(",
                "(scene.parent/'satellites/iss.omm.csv').write_bytes(b'changed')\n out.write_bytes(",
            )
        )
        with self.assertRaisesRegex(ValueError, "inventory changed"):
            scene_pack.preview_pack(self.archive, self.root / "mutated.png", renderer=self.renderer)
        self.assertFalse((self.root / "mutated.png").exists())
