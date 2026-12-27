"""Record capability discovery deliberately does not validate field values."""

from pathlib import Path
import tempfile
import unittest

from configurator.declarative import DEFAULT_TOML_SOURCE, DEFAULT_SOURCE, SceneSession
from configurator.satellite_record_requirements import (
    CAPABILITY,
    SATELLITES_V2,
    ARCS_V2,
    MARKERS_V2,
    MARKER_BODY_POSITION,
    MARKER_BODY_LIGHT_TIME,
    MARKER_BODY_LIGHT_TIME_EXTENDED,
    MARKER_COMPANION_POSITION,
    MARKER_COMPANION_LIGHT_TIME,
    MARKER_COMPANION_TRACK_LIGHT_TIME,
    _marker_scan,
    _satellite_scan,
    _arc_scan,
    LEGACY_WARNING,
    lexical_requirements,
    snapshot,
    scene_satellite_paths,
    marker_paths_from_document,
    refuse_unbound_records,
)
from tests.configurator.test_declarative_editor import fake_renderer


class LexicalTests(unittest.TestCase):
    def test_companion_named_records_preserve_existing_target_only_support(self):
        from configurator.scene_features import snapshot_scene

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "markers").mkdir()
            (root / "markers/named.txt").write_text("position=Sun {} color=red\n")
            for table, expected in (
                ("layers", {MARKER_BODY_POSITION}),
                ("system.bodies.earth.layers", {MARKER_BODY_POSITION}),
                ("system.bodies.EARTH.layers", {MARKER_BODY_POSITION}),
                ("system.bodies.moon.layers", {MARKER_BODY_POSITION, MARKER_COMPANION_POSITION}),
                ("system.defaults.layers", {MARKER_BODY_POSITION, MARKER_COMPANION_POSITION}),
            ):
                for light in (False, True):
                    raw = (
                        '[target]\nbody="earth"\n[camera]\nlight_time='
                        + str(light).lower()
                        + f'\n[{table}]\nmarkers=["markers/named.txt"]\n'
                    ).encode()
                    records = snapshot_scene(root, raw, root / "scene.toml")
                    extra = {MARKER_BODY_LIGHT_TIME} if light else set()
                    if light and MARKER_COMPANION_POSITION in expected:
                        extra.add(MARKER_COMPANION_LIGHT_TIME)
                    self.assertEqual(set(records.required_features), expected | extra)
                    records.verify(root)
            raw = b'[target]\nbody="earth"\n[camera]\nobserver_track="origin/track.txt"\nlight_time=true\n[system.bodies.moon.layers]\nmarkers=["markers/named.txt"]\n'
            records = snapshot_scene(root, raw, root / "scene.toml")
            self.assertEqual(
                set(records.required_features),
                {
                    MARKER_BODY_POSITION,
                    MARKER_BODY_LIGHT_TIME,
                    MARKER_BODY_LIGHT_TIME_EXTENDED,
                    MARKER_COMPANION_POSITION,
                    MARKER_COMPANION_LIGHT_TIME,
                    MARKER_COMPANION_TRACK_LIGHT_TIME,
                },
            )
            records.verify(root)
            # A global sky marker has no body host, so leave a named value
            # to native validation, without demanding ground-marker IDs.
            raw = b'[camera]\nlight_time=true\n[layers]\nsky_markers=["markers/named.txt"]\n'
            records = snapshot_scene(root, raw, root / "scene.toml")
            self.assertNotIn(MARKER_BODY_POSITION, records.required_features)
            self.assertNotIn(MARKER_BODY_LIGHT_TIME, records.required_features)

    def test_extended_named_light_time_requires_record_and_camera_together(self):
        from configurator.scene_features import snapshot_scene

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "markers").mkdir()
            (root / "markers/named.txt").write_text("position=Sun {} color=red\n")
            for camera, extra in (
                ('projection="rectangular"\nlight_time=true', {MARKER_BODY_LIGHT_TIME}),
                (
                    'projection="globe"\nobserver_body="moon"\nlight_time=true',
                    {MARKER_BODY_LIGHT_TIME},
                ),
                (
                    'projection="gnomonic"\nlight_time=true',
                    {MARKER_BODY_LIGHT_TIME, MARKER_BODY_LIGHT_TIME_EXTENDED},
                ),
                (
                    "observer_norad_id=25544\nlight_time=true",
                    {MARKER_BODY_LIGHT_TIME, MARKER_BODY_LIGHT_TIME_EXTENDED},
                ),
                (
                    'observer_opposite_body="sun"\nlight_time=true',
                    {MARKER_BODY_LIGHT_TIME, MARKER_BODY_LIGHT_TIME_EXTENDED},
                ),
                (
                    'observer_orbital_plane="above"\nprojection="orthographic"\nlight_time=true',
                    {MARKER_BODY_LIGHT_TIME, MARKER_BODY_LIGHT_TIME_EXTENDED},
                ),
                (
                    'observer_track="origin/track.txt"\nlight_time=true',
                    {MARKER_BODY_LIGHT_TIME, MARKER_BODY_LIGHT_TIME_EXTENDED},
                ),
                ('projection="gnomonic"\nlight_time=false', set()),
            ):
                with self.subTest(camera=camera):
                    raw = (
                        "[camera]\n" + camera + '\n[layers]\nmarkers=["markers/named.txt"]\n'
                    ).encode()
                    records = snapshot_scene(root, raw, root / "scene.toml")
                    self.assertEqual(set(records.required_features), {MARKER_BODY_POSITION} | extra)
                    records.verify(root)
            (root / "markers/named.txt").write_text("15 20 {} color=red\n")
            raw = b'[camera]\nprojection="gnomonic"\nlight_time=true\n[layers]\nmarkers=["markers/named.txt"]\n'
            self.assertEqual(snapshot_scene(root, raw, root / "scene.toml").required_features, ())

    def test_scoped_satellites_and_sky_marker_records_are_bound(self):
        document = {
            "layers": {"satellites": ["satellites/primary"], "sky_markers": ["markers/sky"]},
            "system": {
                "defaults": {"layers": {"satellites": ["satellites/default"]}},
                "bodies": {
                    "earth": {"layers": {"satellites": ["satellites/default", "satellites/earth"]}}
                },
            },
        }
        paths = scene_satellite_paths(document)
        self.assertEqual(paths, ("satellites/primary", "satellites/default", "satellites/earth"))
        annotations = marker_paths_from_document(document)
        self.assertEqual(annotations, (("sky_markers", "markers/sky"),))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "satellites").mkdir()
            (root / "markers").mkdir()
            for path in paths:
                (root / path).write_bytes(b"25544 circle=0\n")
                (root / f"{path}.tle").write_bytes(b"test catalog")
            (root / "markers/sky").write_bytes(b"15 -20 radius=1\n")
            records = snapshot(root, paths, annotations)
            self.assertEqual(set(records.required_features), {SATELLITES_V2, MARKERS_V2})
            records.verify(root)
            (root / "satellites/earth.omm.csv").write_bytes(b"new catalog")
            with self.assertRaisesRegex(ValueError, "changed"):
                records.verify(root)
        with self.assertRaisesRegex(ValueError, "cannot yet bind"):
            refuse_unbound_records(document, "Legacy transport")

    def test_baseline_and_quote_brace_comment_boundaries(self):
        raw = b'# comment circle=0\n25544 "circle=0 # text" color="yellow" trail={orbit,-30,30,5} altcirc=5 # bogus=1\n'
        self.assertEqual(lexical_requirements(raw, "satellites/test"), (True, ()))
        self.assertEqual(lexical_requirements(b"# { circle=1\n\n", "x"), (False, ()))
        # This is the native parser's job, not a second value parser.
        self.assertEqual(lexical_requirements(b"25544 thickness=abc trail=bad\n", "x"), (True, ()))

    def test_new_and_ambiguous_keys_have_locations(self):
        for row, text in (
            (b"25544 circle=0", "circle"),
            (b"25544 arc_thickness=6", "arc_thickness"),
            (b"25544 unknown=1", "unknown"),
            (b"25544 {ISS}", "brace title"),
            (b"25544 trail_output=a.txt", "trail_output"),
            (b"color=red 25544", "before ID"),
            (b"25544 25545", "first unique"),
            (b'25544 "unclosed', "unclosed"),
            (b"25544 \xff", "UTF-8"),
            (b"25544 " + b"a" * 511, "overlong"),
        ):
            with self.subTest(row=row):
                has_rows, issues = lexical_requirements(b"# header\n" + row, "satellites/test")
                self.assertTrue(has_rows)
                self.assertEqual(issues[0][:2], ("satellites/test", 2))
                self.assertIn(text, " ".join(message for _, _, message in issues))

    def test_v2_triggers_not_confused_with_values_and_late_diagnostics(self):
        rows = (
            b'"" 25544',
            b"{name # comment} 25544",
            b"color=red 25544",
            b"25544 circle=0",
            b"25544 arc_thickness=2",
        )
        for row in rows:
            with self.subTest(row=row):
                _, _, issues = _satellite_scan(b"# comment\n" + row, "sat")
                self.assertEqual(issues[0][:4], (SATELLITES_V2, "layers.satellites", "sat", 2))
        self.assertFalse(
            _satellite_scan(
                b'25544 "circle=0 # text" trail={orbit,-30,30,5} altcirc=5 altcirc=7 # arc_thickness=2\n',
                "sat",
            )[2]
        )
        self.assertTrue(
            _satellite_scan(b"25544 unknown=1\n" * 8193 + b"25544 circle=0\n", "sat")[2]
        )
        self.assertFalse(
            _arc_scan(b'1 2 3 4 color="x#arc_thickness=1" # arc_thickness=2', "arc", "arcs")
        )
        for field in ("arcs", "sky_arcs"):
            for row in (b"1 2 3 4 arc_thickness=1", b"1 color=red 2 3 4", b"radius=1 1 2 3 4"):
                self.assertEqual(
                    _arc_scan(b"# header\n" + row, "arc", field)[0][:4],
                    (ARCS_V2, "layers." + field, "arc", 2),
                )

    def test_marker_v2_requires_keys_and_interleaving_but_not_quoted_values(self):
        for field in ("markers", "optional_markers"):
            for row in (
                b"1 2 radius=1",
                b"1 2 min_radius=0",
                b"1 2 max_radius=9",
                b"1 2 min_radius_for_markers=1",
                b"1 2 lang=fr",
                b'"" 1 2',
                b"1 color=red 2",
                b"{Label # text} 1 2",
            ):
                self.assertEqual(
                    _marker_scan(b"# header\n" + row, "marker", field)[0][:4],
                    (MARKERS_V2, "layers." + field, "marker", 2),
                )
            self.assertFalse(
                _marker_scan(
                    b'1 2 {radius=1 # lang=fr} color="red" # max_radius=5', "marker", field
                )
            )
            self.assertEqual(
                _marker_scan(b'1 2 "" position=mars', "marker", field)[0][0], MARKER_BODY_POSITION
            )

    def test_named_position_has_independent_capability_and_unhidden_late_request(self):
        for field in ("markers", "optional_markers"):
            self.assertFalse(_marker_scan(b'1 2 "" position=pixel # position=Sun', "marker", field))
            self.assertFalse(
                _marker_scan(b"1 2 {position=Sun # note} position=absolute", "marker", field)
            )
            for row in (
                b"position=Sun {}",
                b"{} position=mars",
                b"position=random",
                b"1 2 position=Earth",
            ):
                self.assertIn(
                    MARKER_BODY_POSITION, {r[0] for r in _marker_scan(row, "marker", field)}
                )
            self.assertEqual(
                {
                    r[0]
                    for r in _marker_scan(
                        b"1 2 radius=1\n" * 20 + b"position=Sun {}", "marker", field
                    )
                },
                {MARKERS_V2, MARKER_BODY_POSITION},
            )


class SessionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "satellites" / "test"
        self.source.parent.mkdir()
        self.source.write_bytes(b'25544 "ISS" color=red\n')
        self.catalog = self.source.with_suffix(".tle")
        self.catalog.write_bytes(b"synthetic orbital bytes")
        self.anchor = self.root / "config" / "scene.toml"
        self.anchor.parent.mkdir()
        self.t = DEFAULT_TOML_SOURCE + '\n[layers]\nsatellites = ["satellites/test"]\n'
        self.j = DEFAULT_SOURCE.replace(
            '"output":', '"layers": {"satellites": ["satellites/test"]}, "output":'
        )

    def session(self, *, features=None, suffix="toml"):
        renderer = fake_renderer(self.root, scene_features=features)
        session = SceneSession(
            self.anchor.with_suffix("." + suffix), renderer, project_root=self.root
        )
        self.addAsyncCleanup(session.close)
        return session

    async def test_old_baseline_preview_warns_and_unknown_refuses(self):
        for suffix, draft in (("toml", self.t), ("json", self.j)):
            with self.subTest(suffix=suffix):
                s = self.session(suffix=suffix)
                self.source.write_bytes(b'25544 "ISS" color=red\n')
                ok, entries = await s.validate(draft)
                self.assertTrue(ok)
                self.assertEqual(entries[0]["code"], "legacy_satellite_validation")
                self.assertIn(LEGACY_WARNING, (await s.preview(draft)).warnings)
                self.source.write_bytes(b"25544 thickness=abc\n")
                # A legacy validator may accept malformed known values.
                ok, entries = await s.validate(draft)
                self.assertTrue(ok)
                self.assertIn("malformed known values", entries[0]["message"])
                self.source.write_bytes(b"# comment\n25544 circle=0\n")
                ok, entries = await s.validate(draft)
                self.assertFalse(ok)
                self.assertEqual(entries[0]["path"], "satellites/test")
                self.assertEqual(entries[0]["line"], 2)
                self.assertIn("circle", entries[0]["message"])
                with self.assertRaisesRegex(ValueError, "satellites/test:2"):
                    await s.preview(draft)

    async def test_new_diagnostics_renderer_remains_authority(self):
        s = self.session(features=[CAPABILITY])
        self.source.write_bytes(b"25544 unknown=0\n")
        # The stub accepts this source. Real candidate validation warns, not
        # rejected by lexical preflight, and parses values natively.
        self.assertEqual(await s.validate(self.t), (True, []))
        self.assertTrue((await s.preview(self.t)).path.is_file())

    async def test_v1_only_refuses_satellite_v2_and_v2_accepts(self):
        for row in (
            b"25544 circle=0",
            b"25544 arc_thickness=2",
            b"{ISS # title} 25544",
            b'"" 25544',
        ):
            with self.subTest(row=row):
                self.source.write_bytes(row + b"\n")
                for features in (None, [CAPABILITY], [CAPABILITY, SATELLITES_V2]):
                    s = self.session(features=features)
                    valid, entries = await s.validate(self.t)
                    if features and SATELLITES_V2 in features:
                        self.assertTrue(valid)
                        self.assertTrue((await s.preview(self.t)).path.is_file())
                    else:
                        self.assertFalse(valid)
                        self.assertIn(SATELLITES_V2, entries[0]["message"])
                        with self.assertRaisesRegex(ValueError, SATELLITES_V2):
                            await s.preview(self.t)

    async def test_arc_v2_gate_and_sequence_preflight(self):
        arc = self.root / "arcs" / "test"
        arc.parent.mkdir()
        for field in ("arcs", "sky_arcs"):
            draft = DEFAULT_TOML_SOURCE + f'\n[layers]\n{field} = ["arcs/test"]\n'
            for features in ([CAPABILITY], [CAPABILITY, ARCS_V2]):
                s = self.session(features=features)
                arc.write_bytes(b"1 2 3 4 thickness=2\n")
                self.assertTrue((await s.validate(draft))[0])
                arc.write_bytes(b"# header\n1 2 arc_thickness=2 3 4\n")
                valid, entries = await s.validate(draft)
                if ARCS_V2 in features:
                    self.assertTrue(valid)
                    self.assertTrue((await s.preview(draft)).path.is_file())
                else:
                    self.assertFalse(valid)
                    self.assertEqual(entries[0]["field"], "layers." + field)
                    self.assertEqual(entries[0]["line"], 2)
                    with self.assertRaisesRegex(ValueError, ARCS_V2):
                        await s.preview(draft)
                    with self.assertRaisesRegex(ValueError, ARCS_V2):
                        await s.export_sequence(
                            draft,
                            self.root / "frames",
                            start="2026-12-05T00:00:00Z",
                            end="2026-12-05T00:01:00Z",
                            step=60,
                        )
                    self.assertFalse((self.root / "frames").exists())

    async def test_marker_v2_preflight_all_transports_and_optional_absence(self):
        marker = self.root / "markers" / "test"
        for field in ("markers", "optional_markers"):
            draft = DEFAULT_TOML_SOURCE + f'\n[layers]\n{field} = ["markers/test"]\n'
            for features in (
                [CAPABILITY, SATELLITES_V2, ARCS_V2],
                [CAPABILITY, SATELLITES_V2, ARCS_V2, MARKERS_V2],
            ):
                s = self.session(features=features)
                marker.parent.mkdir(exist_ok=True)
                marker.write_bytes(b'1 2 "" color=red\n')
                self.assertTrue((await s.validate(draft))[0])
                marker.write_bytes(b"# header\n{} 1 color=red 2 radius=1 lang=fr\n")
                valid, entries = await s.validate(draft)
                if MARKERS_V2 in features:
                    self.assertTrue(valid)
                    self.assertTrue((await s.preview(draft)).path.is_file())
                else:
                    self.assertFalse(valid)
                    self.assertEqual(entries[0]["field"], "layers." + field)
                    self.assertEqual(entries[0]["line"], 2)
                    with self.assertRaisesRegex(ValueError, MARKERS_V2):
                        await s.preview(draft)
                    with self.assertRaisesRegex(ValueError, MARKERS_V2):
                        await s.export_sequence(
                            draft,
                            self.root / "frames",
                            start="2026-12-05T00:00:00Z",
                            end="2026-12-05T00:01:00Z",
                            step=60,
                        )
                    self.assertFalse((self.root / "frames").exists())
                marker.unlink()
                if field == "optional_markers":
                    self.assertTrue((await s.validate(draft))[0])

    async def test_named_body_gate_is_separate_from_marker_v2(self):
        marker = self.root / "markers/test"
        marker.parent.mkdir()
        marker.write_bytes(b"position=Sun {}\n")
        draft = DEFAULT_TOML_SOURCE + '\n[layers]\nmarkers=["markers/test"]\n'
        preceding = [CAPABILITY, SATELLITES_V2, ARCS_V2, MARKERS_V2]
        for features in (preceding, preceding + [MARKER_BODY_POSITION]):
            session = self.session(features=features)
            valid, entries = await session.validate(draft)
            if MARKER_BODY_POSITION in features:
                self.assertTrue(valid)
                self.assertTrue((await session.preview(draft)).path.is_file())
            else:
                self.assertFalse(valid)
                self.assertIn(MARKER_BODY_POSITION, entries[0]["message"])
                with self.assertRaisesRegex(ValueError, MARKER_BODY_POSITION):
                    await session.preview(draft)
                with self.assertRaisesRegex(ValueError, MARKER_BODY_POSITION):
                    await session.export_sequence(
                        draft,
                        self.root / "frames",
                        start="2026-12-05T00:00:00Z",
                        end="2026-12-05T00:01:00Z",
                        step=60,
                    )
                self.assertFalse((self.root / "frames").exists())

    async def test_named_light_time_and_scoped_record_gates(self):
        marker = self.root / "markers/test"
        marker.parent.mkdir()
        marker.write_text("position=Sun {}\n")
        for scoped in (
            "[layers]",
            "[system.bodies.earth.layers]",
            "[system.bodies.moon.layers]",
            "[system.defaults.layers]",
        ):
            draft = (
                DEFAULT_TOML_SOURCE.replace("[camera]", "[camera]\nlight_time=true")
                + f'\n{scoped}\nmarkers=["markers/test"]\n'
            )
            features = [CAPABILITY, SATELLITES_V2, ARCS_V2, MARKERS_V2, MARKER_BODY_POSITION]
            if scoped != "[layers]":
                features.append("system.body_ground_layers.v1")
            session = self.session(features=features)
            valid, entries = await session.validate(draft)
            self.assertFalse(valid)
            self.assertIn(MARKER_BODY_LIGHT_TIME, entries[0]["message"])
            self.assertEqual("markers/test", entries[0]["path"])
            with self.assertRaisesRegex(ValueError, MARKER_BODY_LIGHT_TIME):
                await session.preview(draft)
            with self.assertRaisesRegex(ValueError, MARKER_BODY_LIGHT_TIME):
                await session.export_sequence(
                    draft,
                    self.root / "frames",
                    start="2026-12-05T00:00:00Z",
                    end="2026-12-05T00:01:00Z",
                    step=60,
                )
            self.assertFalse((self.root / "frames").exists())
            companion = scoped in ("[system.bodies.moon.layers]", "[system.defaults.layers]")
            geometric = draft.replace("light_time=true", "light_time=false")
            valid, diagnostics = await session.validate(geometric)
            self.assertEqual(valid, not companion)
            if companion:
                self.assertIn(MARKER_COMPANION_POSITION, diagnostics[0]["message"])
                # New companion geometry is independently negotiated; the
                # extended light-time capability is separate again.
                features.append(MARKER_COMPANION_POSITION)
                session = self.session(features=features + [MARKER_BODY_LIGHT_TIME])
                self.assertTrue((await session.validate(geometric))[0])
                valid, diagnostics = await session.validate(draft)
                self.assertFalse(valid)
                self.assertIn(MARKER_COMPANION_LIGHT_TIME, diagnostics[0]["message"])
                features.append(MARKER_COMPANION_LIGHT_TIME)
            session = self.session(features=features + [MARKER_BODY_LIGHT_TIME])
            self.assertTrue((await session.validate(draft))[0])
            self.assertTrue((await session.preview(draft)).path.is_file())
        marker.write_text("1 2 {}\n")
        self.assertTrue((await self.session(features=features).validate(draft))[0])

    async def test_integrated_map_requirements_are_separate_from_record_diagnostics(self):
        from configurator.scene_features import (
            FEATURE_PATHS,
            KNOWN_SCENE_FEATURES,
            required_scene_features,
        )

        draft = self.t.replace(
            "[maps]",
            '[maps]\nquality = "legacy"\nbounds_deg = [40, -180, -30, 180]\n'
            "bounds_fallback_rgb = [12, 34, 56]\ncloud_ssec = false",
        )
        self.assertEqual(
            set(required_scene_features(draft.encode(), self.anchor)), set(FEATURE_PATHS)
        )
        self.assertNotIn(CAPABILITY, FEATURE_PATHS)
        self.assertIn(CAPABILITY, KNOWN_SCENE_FEATURES)
        s = self.session(features=list(FEATURE_PATHS))
        ok, entries = await s.validate(draft)
        self.assertTrue(ok)
        self.assertEqual(entries[0]["code"], "legacy_satellite_validation")
        self.source.write_bytes(b"25544 circle=0\n")
        ok, entries = await s.validate(draft)
        self.assertFalse(ok)
        self.assertIn(SATELLITES_V2, entries[0]["message"])
        s2 = self.session(features=[CAPABILITY])
        ok, entries = await s2.validate(draft)
        self.assertFalse(ok)
        self.assertIn("maps.bounds_deg", entries[0]["message"])
        s3 = self.session(features=list(KNOWN_SCENE_FEATURES))
        self.assertEqual(await s3.validate(draft), (True, []))

    async def test_changed_selector_or_companion_refuses_result(self):
        for asset in (self.source, self.catalog):
            with self.subTest(asset=asset):
                s = self.session(features=[CAPABILITY])
                script = s.renderer.read_text()
                s.renderer.write_text(
                    script.replace(
                        "sys.stdout.buffer.write(",
                        f"open({str(asset)!r},'ab').write(b'changed')\nsys.stdout.buffer.write(",
                    )
                )
                with self.assertRaisesRegex(ValueError, "changed"):
                    await s.preview(self.t)
                self.assertIsNone(s.preview_snapshot)
                self.source.write_bytes(b'25544 "ISS" color=red\n')
                self.catalog.write_bytes(b"synthetic orbital bytes")

    async def test_empty_and_baseline_satellites_legacy_sequence_compatibility(self):
        s = self.session()
        original = s.renderer.read_text()
        s.renderer.write_text(
            original.replace(
                "assert args[-2:] == ['--output', '-']",
                "if args[0] == '--timeline':\n    from pathlib import Path\n    dest=Path(args[args.index('--output-dir')+1]);dest.mkdir();(dest/'index.tsv').write_text('complete');raise SystemExit(0)\nassert args[-2:] == ['--output', '-']",
            )
        )
        for name, content in (
            ("empty", b"# empty selector\n"),
            ("baseline", b'25544 "ISS" color=red\n'),
        ):
            self.source.write_bytes(content)
            s._scene_capability_cache = None
            self.assertTrue((await s.validate(self.t))[0])
            self.assertTrue((await s.preview(self.t)).path.is_file())
            dest = self.root / f"frames-{name}"
            self.assertEqual(
                await s.export_sequence(
                    self.t, dest, start="2026-12-05T00:00:00Z", end="2026-12-05T00:01:00Z", step=60
                ),
                dest,
            )
            self.assertTrue((dest / "index.tsv").is_file())
            self.assertIn("not a dependency-certified", s.sequence_warnings)
            if name == "baseline":
                self.assertIn("Legacy satellite validation", s.sequence_warnings)

    def test_optional_marker_absence_and_changed_marker_are_stamped(self):
        path = self.root / "markers" / "optional"
        records = snapshot(self.root, (), (("optional_markers", "markers/optional"),))
        records.verify(self.root)
        path.parent.mkdir()
        path.write_bytes(b"1 2 radius=1\n")
        with self.assertRaisesRegex(ValueError, "changed"):
            records.verify(self.root)
        records = snapshot(self.root, (), (("optional_markers", "markers/optional"),))
        self.assertIn(MARKERS_V2, records.required_features)
        path.write_bytes(b"1 2 radius=2\n")
        with self.assertRaisesRegex(ValueError, "changed"):
            records.verify(self.root)

    def test_absent_arc_is_stamped_and_native_diagnostics_remain_authoritative(self):
        path = self.root / "arcs" / "unpublished"
        records = snapshot(self.root, (), (("arcs", "arcs/unpublished"),))
        records.verify(self.root)
        path.parent.mkdir()
        path.write_bytes(b"1 2 arc_thickness=2 3 4\n")
        with self.assertRaisesRegex(ValueError, "changed"):
            records.verify(self.root)

    def test_path_escape_symlink_and_companion_shadow(self):
        first = snapshot(self.root, ("satellites/test",))
        self.source.with_name("test.omm.csv").write_bytes(b"new companion")
        with self.assertRaisesRegex(ValueError, "changed"):
            first.verify(self.root)
        self.catalog.unlink()
        self.catalog.symlink_to(self.source)
        linked = snapshot(self.root, ("satellites/test",), allow_external=False)
        linked.verify(self.root)
        self.catalog.unlink()
        with tempfile.TemporaryDirectory() as external:
            target = Path(external) / "catalog.tle"
            target.write_bytes(b"synthetic orbital bytes")
            self.catalog.symlink_to(target)
            with self.assertRaisesRegex(ValueError, "changed"):
                linked.verify(self.root)
            local = snapshot(self.root, ("satellites/test",))
            local.verify(self.root)
            with self.assertRaisesRegex(ValueError, "contained record target.*satellites/test.tle"):
                snapshot(self.root, ("satellites/test",), allow_external=False)

    async def test_linked_ground_records_and_large_lists_preserve_old_preview(self):
        markers = self.root / "markers"
        arcs = self.root / "arcs"
        archive = self.root / "archives"
        for folder in (markers, arcs, archive):
            folder.mkdir()
        (archive / "marker").write_text('1 2 "" color=red\n')
        (archive / "arc").write_text("1 2 3 4 color=red\n")
        (markers / "link").symlink_to(archive / "marker")
        (arcs / "link").symlink_to(archive / "arc")
        for index in range(40):
            (markers / f"p{index}").write_text('1 2 ""\n')
            (arcs / f"p{index}").write_text("1 2 3 4\n")
        import json

        marker_paths = ["markers/link", *(f"markers/p{i}" for i in range(40))]
        arc_paths = ["arcs/link", *(f"arcs/p{i}" for i in range(40))]
        draft = (
            DEFAULT_TOML_SOURCE
            + "\n[layers]\nmarkers="
            + json.dumps(marker_paths)
            + "\noptional_markers="
            + json.dumps(marker_paths)
            + "\narcs="
            + json.dumps(arc_paths)
            + "\n"
        )
        s = self.session()
        self.assertTrue((await s.validate(draft))[0])
        self.assertTrue((await s.preview(draft)).path.is_file())
        records = snapshot(
            self.root,
            (),
            (("markers", "markers/link"), ("arcs", "arcs/link")),
            allow_external=False,
        )
        records.verify(self.root)
        (markers / "link").unlink()
        (markers / "link").symlink_to(archive / "arc")
        with self.assertRaisesRegex(ValueError, "changed"):
            records.verify(self.root)

    async def test_absent_satellite_selector_draws_and_is_bound_as_absent(self):
        self.source.unlink()
        session = self.session()
        self.assertTrue((await session.validate(self.t))[0])
        self.assertTrue((await session.preview(self.t)).path.is_file())
        absent = snapshot(self.root, ("satellites/test",))
        self.source.write_text('25544 "ISS" color=red\n')
        with self.assertRaisesRegex(ValueError, "changed"):
            absent.verify(self.root)

    async def test_external_record_link_local_compatibility_and_loop_diagnostic(self):
        markers = self.root / "markers"
        markers.mkdir()
        link = markers / "link"
        with tempfile.TemporaryDirectory() as external:
            target = Path(external) / "marker"
            target.write_text('1 2 ""\n')
            link.symlink_to(target)
            draft = DEFAULT_TOML_SOURCE + '\n[layers]\nmarkers=["markers/link"]\n'
            session = self.session()
            self.assertTrue((await session.validate(draft))[0])
            self.assertTrue((await session.preview(draft)).path.is_file())
            with self.assertRaisesRegex(ValueError, "contained record target"):
                snapshot(self.root, (), (("markers", "markers/link"),), allow_external=False)
            link.unlink()
            link.symlink_to(link)
            valid, entries = await session.validate(draft)
            self.assertFalse(valid)
            self.assertIn("markers/link", str(entries))
