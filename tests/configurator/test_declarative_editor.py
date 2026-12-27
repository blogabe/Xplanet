"""Exercise the opt-in editor separately from the legacy Configurator view."""

import base64
import json
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
import sys

from configurator.declarative import (
    DEFAULT_SOURCE,
    DEFAULT_TOML_SOURCE,
    SOURCE_LIMIT,
    BoundedBytes,
    BoundedFile,
    SceneSession,
    copy_name,
    read_scene,
    save_copy,
)


# A complete 1 x 1 RGBA PNG generated without external image tools.
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNwaPj/HwAFggK/465+UQAAAABJRU5ErkJggg=="


def fake_renderer(
    parent,
    *,
    expected_source=None,
    scene_features=None,
    first_probe_failure=None,
    cspice=False,
    freetype=False,
):
    report = {
        "schema_version": 1,
        "version": "2.2.4",
        "profile": "toml-runtime",
        "codecs": ["PNG"],
        "tle_catalog_ids": ["Alpha-5"],
        "freetype": freetype,
        "cspice": {"compiled": cspice, "version": "CSPICE_N0067" if cspice else None},
        "frame_pipe": 1,
        "authored_frame_worker": 1,
        "display_label_scale": 1,
    }
    if scene_features is not None:
        report["scene_features"] = scene_features
    renderer = parent / "stub-renderer"
    failure = ""
    if first_probe_failure:
        marker = parent / "probe-attempt"
        action = {
            "exit": "raise SystemExit(1)",
            "timeout": "time.sleep(8)",
            "malformed": "print('not JSON'); raise SystemExit(0)",
        }[first_probe_failure]
        failure = (
            f"marker = {str(marker)!r}\n"
            "if args == ['--capabilities'] and not os.path.exists(marker):\n"
            "    open(marker, 'w').close()\n"
            f"    {action}\n"
        )
    renderer.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys, time, base64, tomllib\n"
        "args = sys.argv[1:]\n"
        + failure
        + "if args == ['--version']: print('Xplanet 2.2.4 TOML runtime\\nCompiled with support for:\\n\\tPNG'); raise SystemExit(0)\n"
        f"if args == ['--capabilities']: print({json.dumps(report)!r}); raise SystemExit(0)\n"
        "assert args[args.index('--scene') + 1].startswith('/')\n"
        "assert '--stdin' in args\n"
        "assert os.getcwd() != os.path.dirname(args[args.index('--scene') + 1])\n"
        "raw = sys.stdin.buffer.read()\n"
        + (f"assert raw == {expected_source!r}\n" if expected_source is not None else "")
        + "try:\n"
        "    filename = args[args.index('--scene') + 1]\n"
        "    data = tomllib.loads(raw.decode()) if filename.endswith('.toml') else json.loads(raw)\n"
        "    if data.get('ill_behaved') == 'sleep': time.sleep(20)\n"
        "    valid = data.get('schema_version') == 1\n"
        "except ValueError:\n"
        "    valid = False\n"
        "if args[0] == '--validate':\n"
        "    print(json.dumps({'schema_version':1, 'valid':valid, 'diagnostics':[] if valid else "
        "[{'severity':'error','message':'invalid scene'}]}))\n"
        "    print('This stderr must not enter JSON.', file=sys.stderr)\n"
        "    raise SystemExit(0 if valid else 1)\n"
        "assert args[-2:] == ['--output', '-']\n"
        "if not valid:\n"
        "    print('Render refused.', file=sys.stderr)\n"
        "    raise SystemExit(1)\n"
        f"sys.stdout.buffer.write(base64.b64decode({PNG!r}))\n",
        encoding="utf-8",
    )
    renderer.chmod(0o700)
    return renderer


class DeclarativeEditorFilesTest(unittest.TestCase):
    def test_open_and_save_are_bounded_and_never_replace_original(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path).resolve()
            source = root / "virgin.json"
            self.assertEqual(read_scene(source), (source, DEFAULT_SOURCE))
            self.assertFalse(source.exists())

            source.write_text("original", encoding="utf-8")
            self.assertEqual(read_scene(source)[1], "original")
            with self.assertRaisesRegex(ValueError, "already exists"):
                save_copy(source, source.name, DEFAULT_SOURCE)
            for bad in ("../else.json", "/tmp/alternate.json", r"folder\else.json", "copy.txt"):
                with self.assertRaises(ValueError):
                    save_copy(source, bad, DEFAULT_SOURCE)
            self.assertEqual(source.read_text(), "original")

            copy = save_copy(source, "second.json", DEFAULT_SOURCE)
            self.assertEqual(copy.read_text(), DEFAULT_SOURCE)
            self.assertEqual(copy.stat().st_mode & 0o777, 0o600)

            outside = root / "outside.json"
            outside.write_text("no", encoding="utf-8")
            linked = root / "link.json"
            linked.symlink_to(outside)
            with self.assertRaises(OSError):
                read_scene(linked)
            with self.assertRaisesRegex(ValueError, "already exists"):
                save_copy(source, linked.name, DEFAULT_SOURCE)
            self.assertEqual(outside.read_text(), "no")

            source.write_bytes(b" " * (SOURCE_LIMIT + 1))
            with self.assertRaisesRegex(ValueError, "at most 1 MiB"):
                read_scene(source)
            with self.assertRaisesRegex(ValueError, "exceeds 1 MiB"):
                save_copy(source, "large.json", " " * (SOURCE_LIMIT + 1))
            self.assertFalse((root / "large.json").exists())

    def test_toml_copies_preserve_source_without_renaming_its_format(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path).resolve()
            source = root / "virgin.scene.toml"
            self.assertEqual(read_scene(source), (source, DEFAULT_TOML_SOURCE))
            source.write_bytes(DEFAULT_TOML_SOURCE.encode())
            original = source.read_bytes()
            name = copy_name(source)
            self.assertEqual(name, "virgin-copy.scene.toml")
            copied = save_copy(source, name, DEFAULT_TOML_SOURCE + "# Draft\n")
            self.assertEqual(copied.read_bytes(), original + b"# Draft\n")
            self.assertEqual(source.read_bytes(), original)
            with self.assertRaisesRegex(ValueError, "same scene format"):
                save_copy(source, "wrong.json", DEFAULT_TOML_SOURCE)
            with self.assertRaisesRegex(ValueError, "already exists"):
                save_copy(source, name, DEFAULT_TOML_SOURCE)

    def test_binary_stdout_budget_is_exclusive(self):
        capture = BoundedBytes(4, "test output")
        capture.feed(b"abcd")
        self.assertEqual(capture.value(), b"abcd")
        capture.feed(b"overflow")
        self.assertEqual(len(capture.data), 4)
        with self.assertRaisesRegex(ValueError, "exceeds"):
            capture.value()

    def test_preview_stdout_stops_writing_after_budget(self):
        stored = BytesIO()
        capture = BoundedFile(stored, 4)
        capture.feed(b"abcd")
        capture.feed(b"e")
        capture.feed(b"ffff")
        with self.assertRaisesRegex(ValueError, "encoded byte limit"):
            capture.value()
        self.assertEqual(stored.getvalue(), b"abcd")


class DeclarativeEditorSessionTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.anchor = self.root / "draft.json"
        self.renderer = fake_renderer(self.root)
        self.session = SceneSession(self.anchor, self.renderer)
        self.addAsyncCleanup(self.session.close)

    async def test_stdin_validation_preview_and_retention(self):
        self.assertEqual(await self.session.validate(DEFAULT_SOURCE), (True, []))
        invalid, errors = await self.session.validate("{unclosed")
        self.assertFalse(invalid)
        self.assertEqual(errors[0]["message"], "invalid scene")

        preview = await self.session.preview(DEFAULT_SOURCE)
        self.assertEqual((preview.width, preview.height), (1, 1))
        self.assertEqual(preview.path.read_bytes(), base64.b64decode(PNG))
        self.assertFalse(self.anchor.exists())
        with self.assertRaisesRegex(ValueError, "Render refused"):
            await self.session.preview("{unclosed")
        self.assertIs(self.session.preview_snapshot, preview)
        self.assertTrue(preview.path.exists())
        with self.assertRaisesRegex(ValueError, "second wait budget"):
            await self.session.preview('{"ill_behaved":"sleep"}', timeout=0.05)
        self.assertIs(self.session.preview_snapshot, preview)
        self.assertIsNone(self.session.workspace.process)

        new = await self.session.preview(DEFAULT_SOURCE)
        self.assertTrue(new.path.exists())
        self.assertFalse(preview.path.exists())
        output = await self.session.save("explicit.json", DEFAULT_SOURCE)
        self.assertEqual(output.read_text(), DEFAULT_SOURCE)
        self.assertFalse(self.anchor.exists())

    async def test_toml_validate_and_preview_keep_a_toml_anchor(self):
        anchor = self.root / "draft.scene.toml"
        session = SceneSession(anchor, self.renderer)
        self.addAsyncCleanup(session.close)
        self.assertEqual(await session.validate(DEFAULT_TOML_SOURCE), (True, []))
        preview = await session.preview(DEFAULT_TOML_SOURCE)
        self.assertEqual(preview.path.read_bytes(), base64.b64decode(PNG))
        output = await session.save("draft-copy.scene.toml", DEFAULT_TOML_SOURCE)
        self.assertEqual(output.read_text(), DEFAULT_TOML_SOURCE)
        self.assertFalse(anchor.exists())

    async def test_map_quality_source_is_passed_to_renderer_without_rewriting(self):
        for suffix, draft in (
            ("toml", DEFAULT_TOML_SOURCE.replace("[maps]", '[maps]\nquality = "linear" # Opt in')),
            ("json", DEFAULT_SOURCE.replace('"maps": {', '"maps": { "quality": "linear",')),
        ):
            with self.subTest(suffix=suffix):
                renderer = fake_renderer(
                    self.root, expected_source=draft.encode(), scene_features=["maps.quality"]
                )
                anchor = self.root / f"quality.scene.{suffix}"
                session = SceneSession(anchor, renderer)
                self.addAsyncCleanup(session.close)
                self.assertEqual(await session.validate(draft), (True, []))
                preview = await session.preview(draft)
                self.assertEqual(preview.path.read_bytes(), base64.b64decode(PNG))
                saved = await session.save(f"quality-copy.scene.{suffix}", draft)
                self.assertEqual(saved.read_bytes(), draft.encode())
                self.assertFalse(anchor.exists())

    async def test_primary_map_controls_are_passed_to_renderer_without_rewriting(self):
        for suffix, draft in (
            (
                "toml",
                DEFAULT_TOML_SOURCE.replace(
                    "solid_rgb = [83, 133, 167]",
                    'day = "day.png"\ncloud = "cloud.png"\nbounds_deg = [40, -180, -30, 180]\n'
                    "bounds_fallback_rgb = [12, 34, 56] # outside region\ncloud_ssec = true",
                ),
            ),
            (
                "json",
                DEFAULT_SOURCE.replace(
                    '"solid_rgb": [83, 133, 167]',
                    '"day": "day.png", "cloud": "cloud.png", "bounds_deg": [40, -180, -30, 180], '
                    '"bounds_fallback_rgb": [12,34,56], "cloud_ssec": true',
                ),
            ),
        ):
            with self.subTest(suffix=suffix):
                renderer = fake_renderer(
                    self.root,
                    expected_source=draft.encode(),
                    scene_features=[
                        "maps.bounds_deg",
                        "maps.bounds_fallback_rgb",
                        "maps.cloud_ssec",
                    ],
                )
                anchor = self.root / f"primary-maps.scene.{suffix}"
                session = SceneSession(anchor, renderer)
                self.addAsyncCleanup(session.close)
                self.assertEqual(await session.validate(draft), (True, []))
                preview = await session.preview(draft)
                self.assertEqual(preview.path.read_bytes(), base64.b64decode(PNG))
                saved = await session.save(f"primary-maps-copy.scene.{suffix}", draft)
                self.assertEqual(saved.read_bytes(), draft.encode())
                self.assertFalse(anchor.exists())

    async def test_scene_feature_gate_refuses_missing_and_malformed_advertisement(self):
        for suffix, draft in (
            ("toml", DEFAULT_TOML_SOURCE.replace("[maps]", '[maps]\nquality = "legacy"')),
            ("json", DEFAULT_SOURCE.replace('"maps": {', '"maps": { "quality": "linear",')),
        ):
            for reported in (None, [], ["other.feature"], [1], "maps.quality"):
                with self.subTest(suffix=suffix, report=reported):
                    renderer = fake_renderer(self.root, scene_features=reported)
                    session = SceneSession(self.root / f"require.{suffix}", renderer)
                    self.addAsyncCleanup(session.close)
                    ok, diagnostics = await session.validate(draft)
                    self.assertFalse(ok)
                    self.assertEqual(diagnostics[0]["code"], "renderer_capability")
                    self.assertIn("maps.quality", diagnostics[0]["message"])
                    with self.assertRaisesRegex(ValueError, "maps.quality"):
                        await session.preview(draft)
                    # Existing source with no feature use still works.
                    baseline = DEFAULT_TOML_SOURCE if suffix == "toml" else DEFAULT_SOURCE
                    self.assertEqual(await session.validate(baseline), (True, []))

    async def test_primary_map_capability_keys_each_refuse_legacy_renderer(self):
        for suffix, baseline in (("toml", DEFAULT_TOML_SOURCE), ("json", DEFAULT_SOURCE)):
            for field, value in (
                ("bounds_deg", [40, -180, -30, 180]),
                ("bounds_fallback_rgb", [12, 34, 56]),
                ("cloud_ssec", False),
                ("cloud_ssec", True),
            ):
                with self.subTest(suffix=suffix, field=field, value=value):
                    if suffix == "toml":
                        draft = baseline.replace("[maps]", f"[maps]\n{field} = {json.dumps(value)}")
                    else:
                        draft = baseline.replace(
                            '"maps": {', f'"maps": {{ "{field}": {json.dumps(value)},'
                        )
                    others = [
                        identifier
                        for identifier in (
                            "maps.bounds_deg",
                            "maps.bounds_fallback_rgb",
                            "maps.cloud_ssec",
                        )
                        if identifier != f"maps.{field}"
                    ]
                    for scene_features in (None, others):
                        renderer = fake_renderer(self.root, scene_features=scene_features)
                        session = SceneSession(self.root / f"required.{suffix}", renderer)
                        self.addAsyncCleanup(session.close)
                        ok, diagnostics = await session.validate(draft)
                        self.assertFalse(ok)
                        self.assertEqual(diagnostics[0]["code"], "renderer_capability")
                        self.assertIn(f"maps.{field}", diagnostics[0]["message"])
                        with self.assertRaisesRegex(ValueError, f"maps.{field}"):
                            await session.preview(draft)
                        # Existing controls remain compatible without negotiated IDs.
                        if suffix == "toml":
                            tuning = baseline.replace(
                                "[maps]",
                                "[maps]\ncloud_threshold=90\ncloud_gamma=1\nbump_scale=1\nbump_shade=20",
                            )
                        else:
                            tuning = baseline.replace(
                                '"maps": {',
                                '"maps": { "cloud_threshold": 90, "cloud_gamma": 1, "bump_scale": 1, "bump_shade": 20,',
                            )
                        self.assertEqual(await session.validate(tuning), (True, []))
                        self.assertTrue((await session.preview(tuning)).path.is_file())

    async def test_transient_machine_probe_failure_retries_without_reopening(self):
        for mode in ("exit", "timeout", "malformed"):
            with self.subTest(mode=mode):
                folder = self.root / mode
                folder.mkdir()
                renderer = fake_renderer(
                    folder, scene_features=["maps.quality"], first_probe_failure=mode
                )
                draft = DEFAULT_TOML_SOURCE.replace("[maps]", '[maps]\nquality = "legacy"')
                session = SceneSession(folder / "scene.toml", renderer)
                self.addAsyncCleanup(session.close)
                valid, entries = await session.validate(draft, timeout=0.25)
                self.assertFalse(valid)
                self.assertEqual(entries[0]["code"], "renderer_capability_unavailable")
                self.assertIn("Could not read the renderer's capabilities", entries[0]["message"])
                self.assertIsNone(session._scene_capability_cache)
                self.assertEqual(await session.validate(draft), (True, []))
                self.assertTrue((await session.preview(draft)).path.is_file())
                # A successful legacy fallback must not establish a scene
                # capability report; the ordinary diagnostics still use it.
                from configurator.binary_diagnostics import probe

                (folder / "probe-attempt").unlink()
                report = await probe(renderer, timeout=0.25)
                self.assertEqual(report.status, "reported")
                self.assertEqual(report.scene_features, ())
                self.assertTrue(report.raw.startswith("Xplanet 2.2.4"))
                (folder / "probe-attempt").unlink()
                self.assertIsNone(await probe(renderer, timeout=0.25, machine_only=True))

    async def test_invalid_and_unknown_capability_entries_do_not_mask_known_support(self):
        renderer = fake_renderer(
            self.root,
            scene_features=["future.feature"] * 130 + ["maps.quality", None, "maps.quality"],
        )
        draft = DEFAULT_TOML_SOURCE.replace("[maps]", '[maps]\nquality = "linear"')
        session = SceneSession(self.root / "quality-gated.toml", renderer)
        self.addAsyncCleanup(session.close)
        self.assertEqual(await session.validate(draft), (True, []))
        self.assertTrue((await session.preview(draft)).path.is_file())

    async def test_capability_cache_reprobes_same_path_and_version_after_binary_changes(self):
        renderer = fake_renderer(self.root, scene_features=["maps.quality"])
        draft = DEFAULT_TOML_SOURCE.replace("[maps]", '[maps]\nquality = "legacy"')
        session = SceneSession(self.root / "quality-gated.toml", renderer)
        self.addAsyncCleanup(session.close)
        self.assertEqual(await session.validate(draft), (True, []))
        fake_renderer(self.root, scene_features=[])
        self.assertFalse((await session.validate(draft))[0])
        fake_renderer(self.root, scene_features=["maps.quality"])
        self.assertEqual(await session.validate(draft), (True, []))
        # Presence discovery does not replace native syntax validation.
        self.assertFalse((await session.validate(draft + "\n[broken"))[0])

    async def test_editor_uses_explicit_project_root_for_asset_base(self):
        folder = self.root / "config"
        folder.mkdir()
        anchor = folder / "xplanet.toml"
        self.renderer.write_text(
            f"#!{sys.executable}\n"
            "import json, sys\n"
            f"assert sys.argv[1:] == ['--validate', '--scene', {str(anchor)!r}, "
            f"'--project-root', {str(self.root)!r}, '--stdin']\n"
            "assert '[target]' in sys.stdin.read()\n"
            "print(json.dumps({'schema_version':1, 'valid':True, 'diagnostics':[]}))\n",
            encoding="utf-8",
        )
        session = SceneSession(anchor, self.renderer, project_root=self.root)
        self.addAsyncCleanup(session.close)
        self.assertEqual(await session.validate(DEFAULT_TOML_SOURCE), (True, []))
        with self.assertRaisesRegex(ValueError, "inside the explicit project"):
            SceneSession(self.anchor, self.renderer, project_root=folder)

    async def test_legacy_binary_produces_actionable_compatibility_message(self):
        self.renderer.write_text(
            f"#!{sys.executable}\nimport sys\nsys.stderr.write('unsupported --scene')\nraise SystemExit(1)\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "compatible binary with --renderer"):
            await self.session.validate(DEFAULT_SOURCE)
