"""Explicit support inspection uses disposable executables and private state only."""

import base64, contextlib, io, json, os, shutil, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest.mock import patch
from configurator import binary_diagnostics as diagnostic
from configurator.resources import safe
from tests.support import copy_launcher, write_renderer

REPORT = "Xplanet 1.3.1\nCompiled with support for:\n\tPNG\n\tJPEG\n"

ROOT = Path(__file__).resolve().parents[2]


class BinaryDiagnosticTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.binary = self.root / "renderer with spaces"
        self.write("print(" + repr(REPORT) + ',end="")')

    def write(self, body):
        self.binary.write_text("#!" + sys.executable + "\n" + body + "\n")
        self.binary.chmod(0o700)

    async def test_success_keeps_raw_identity_and_cache_roundtrip_without_more_execution(self):
        report = await diagnostic.probe(self.binary)
        self.assertEqual(report.status, "reported")
        self.assertEqual(report.raw, REPORT)
        diagnostic.store(self.root, report)
        before = (self.root / diagnostic.CACHE).read_bytes()
        with patch(
            "configurator.binary_diagnostics.probe", side_effect=AssertionError("no repeat probe")
        ):
            loaded = diagnostic.load(self.root)
        self.assertEqual(loaded, report)
        self.assertTrue(loaded.matches(self.binary))
        self.assertEqual((self.root / diagnostic.CACHE).read_bytes(), before)
        self.assertEqual((self.root / diagnostic.CACHE).stat().st_mode & 0o777, 0o600)

    async def test_replacement_is_stale_and_show_never_executes_new_binary(self):
        report = await diagnostic.probe(self.binary)
        diagnostic.store(self.root, report)
        self.write('raise RuntimeError("must not run on show")')
        with (
            patch(
                "sys.argv",
                ["diagnostic", "--root", str(self.root), "--renderer", str(self.binary), "--show"],
            ),
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(diagnostic.main(), 1)
        self.assertIn("STALE", output.getvalue())
        self.assertIn("does not identify a running process", output.getvalue())

    async def test_failed_odd_invalid_bytes_and_flood_are_unknown_not_unsupported(self):
        for body in (
            'print("unfamiliar version")',
            "print(" + repr(REPORT) + ',end="");raise SystemExit(7)',
            'import os;os.write(1,b"\\xff\\x1b[31m odd")',
            'print("x"*200000)',
        ):
            self.write(body)
            report = await diagnostic.probe(self.binary)
            self.assertNotEqual(report.status, "reported")
            self.assertEqual(report.features, ())
            self.assertLess(len(report.raw), 34000)
            self.assertNotIn("\x1b", safe(report.raw))
            diagnostic.store(self.root, report)
            self.assertEqual(diagnostic.load(self.root).status, report.status)

    async def test_timeout_reaps_owned_group_and_removes_private_workspace(self):
        record = self.root / "private-location"
        self.write(
            "import pathlib,os,time;pathlib.Path("
            + repr(str(record))
            + ").write_text(os.getcwd());time.sleep(30)"
        )
        start = time.monotonic()
        report = await diagnostic.probe(self.binary, timeout=0.3)
        self.assertLess(time.monotonic() - start, 5)
        self.assertIn("unknown", report.status)
        self.assertFalse(Path(record.read_text()).exists())

    async def test_binary_change_during_probe_invalidates_recognized_report(self):
        self.write(
            "import pathlib;print("
            + repr(REPORT)
            + ',end="");p=pathlib.Path(__file__);p.write_text(p.read_text()+"#replacement")'
        )
        report = await diagnostic.probe(self.binary)
        self.assertIn("changed", report.status)

    async def test_version_is_the_only_argument_in_a_private_home(self):
        record = self.root / "arguments.json"
        self.write(
            "import json,os,sys,pathlib;pathlib.Path("
            + repr(str(record))
            + ').write_text(json.dumps([sys.argv,os.environ["HOME"],os.getcwd()]));print('
            + repr(REPORT)
            + ',end="")'
        )
        report = await diagnostic.probe(self.binary)
        self.assertEqual(report.status, "reported")
        args, home, cwd = json.loads(record.read_text())
        self.assertEqual(Path(home).resolve(), Path(cwd).resolve())
        self.assertEqual(args[1:], ["--version"])
        self.assertFalse(Path(home).exists())
        self.assertFalse((self.root / "config").exists())

    async def test_cache_corruption_links_and_oversize_refused_without_replacing_targets(self):
        report = await diagnostic.probe(self.binary)
        diagnostic.store(self.root, report)
        path = self.root / diagnostic.CACHE
        path.write_text("{")
        self.assertIsNone(diagnostic.cached(self.root))
        path.write_bytes(b"x" * (diagnostic.LIMIT + 1))
        self.assertIsNone(diagnostic.cached(self.root))
        path.unlink()
        target = self.root / "keep"
        target.write_bytes(b"original")
        path.symlink_to(target)
        self.assertIsNone(diagnostic.cached(self.root))
        with self.assertRaises(ValueError):
            diagnostic.store(self.root, report)
        self.assertEqual(target.read_bytes(), b"original")

    async def test_atomic_concurrent_cache_writes_remain_complete(self):
        import concurrent.futures

        report = await diagnostic.probe(self.binary)
        diagnostic.store(self.root, report)
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(lambda _: diagnostic.store(self.root, report), range(12)))
        self.assertEqual(diagnostic.load(self.root), report)
        self.assertFalse(list((self.root / diagnostic.CACHE).parent.glob(".binary-evidence-*")))

    @unittest.skipUnless(
        shutil.which("zsh"), "zsh shell routing; core probe/cache tests remain portable"
    )
    async def test_shell_explicit_renderer_and_missing_configuration_are_isolated(self):
        scripts = self.root / "scripts"
        scripts.mkdir()
        entry = scripts / "xplanet.sh"
        copy_launcher(entry)
        # Real stdlib module with disposable shell root; never installed files.
        (scripts / "configurator").symlink_to(
            ROOT / "scripts/configurator", target_is_directory=True
        )
        (scripts / "totalmarker").symlink_to(ROOT / "scripts/totalmarker", target_is_directory=True)
        runner = scripts / "run-totalmarker"
        runner.write_text('#!/bin/sh\nprintf "%s\\n" ' + repr(sys.executable) + "\n")
        runner.chmod(0o700)
        result = subprocess.run(
            [str(entry), "diagnostics", "--renderer", str(self.binary)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Explicit test renderer", result.stdout)
        self.assertNotIn("Recorded file identity", result.stdout)
        self.assertFalse((self.root / diagnostic.CACHE).exists())
        self.assertFalse((self.root / "config").exists())
        saved = subprocess.run(
            [str(entry), "diagnostics", "--save", "--verbose", "--renderer", str(self.binary)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(saved.returncode, 0, saved.stderr)
        self.assertIn("Recorded file identity", saved.stdout)
        self.assertTrue((self.root / diagnostic.CACHE).exists())
        self.write('raise RuntimeError("show must not execute")')
        result = subprocess.run(
            [str(entry), "diagnostics", "--show", "--renderer", str(self.binary)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("STALE", result.stdout)

    async def test_structured_capabilities_take_precedence(self):
        wire = {
            "schema_version": 1,
            "version": "2.2.3",
            "profile": "toml-runtime",
            "codecs": ["PNG", "JPEG"],
            "freetype": True,
            "cspice": {"compiled": True, "version": "N0067"},
            "tle_catalog_ids": ["Alpha-5"],
            "frame_pipe": 1,
            "authored_frame_worker": 1,
            "display_label_scale": 1,
        }
        self.write(
            "import sys; assert sys.argv[1:] == ['--capabilities']; print("
            + repr(json.dumps(wire))
            + ")"
        )
        result = await diagnostic.probe(self.binary)
        self.assertEqual(result.status, "reported")
        self.assertTrue(result.frame_pipe_v1)
        self.assertTrue(result.toml_runtime)
        self.assertIn("CSPICE N0067", result.features)
        self.assertEqual(json.loads(result.raw), wire)

    async def test_222_support_footers_are_not_confused_with_codecs(self):
        report = (
            "Xplanet 2.2.2 (Rust renderer; TOML runtime)\n"
            "Compiled with support for:\n\tPNG\n\tFreeType\n"
            "TLE catalog IDs: Alpha-5\nFrame pipe: 1\n"
            "Authored frame worker: 1\nDisplay label scale: 1\n"
        )
        self.write(
            "import sys; assert sys.argv[1:] == ['--version']; print(" + repr(report) + ',end="")'
        )
        result = await diagnostic.probe(self.binary)
        self.assertTrue(result.frame_pipe_v1)
        self.assertEqual(result.features, ("PNG", "FreeType"))

    @unittest.skipUnless(
        shutil.which("zsh"),
        "zsh desktop diagnostics routing",
    )
    async def test_xp_222_selected_scene_before_first_overlay_refresh(self):
        scripts = self.root / "scripts"
        scripts.mkdir()
        entry = scripts / "xplanet.sh"
        copy_launcher(entry)
        (scripts / "configurator").symlink_to(
            ROOT / "scripts/configurator", target_is_directory=True
        )
        (scripts / "totalmarker").symlink_to(ROOT / "scripts/totalmarker", target_is_directory=True)
        runner = scripts / "run-totalmarker"
        runner.write_text('#!/bin/sh\nprintf "%s\\n" ' + repr(sys.executable) + "\n")
        runner.chmod(0o700)
        for directory in ("config", "maps", "markers", "arcs", "bin", "home"):
            (self.root / directory).mkdir()
        # A valid, tiny PNG keeps the failure local to the overlay being tested.
        png = (
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNwaPj/"
            "HwAFggK/465+UQAAAABJRU5ErkJggg=="
        )
        (self.root / "maps/day.png").write_bytes(base64.b64decode(png))
        # Repeat this same CLI test against the shipped renderer when supplied.
        if candidate := os.environ.get("XP_TEST_222_RENDERER"):
            renderer = Path(candidate).resolve(strict=True)
        else:
            version = (
                "Xplanet 2.2.2 (Rust renderer; TOML runtime)\nCompiled with support for:\n"
                "\tPNG\nFrame pipe: 1\nAuthored frame worker: 1\nDisplay label scale: 1"
            )
            policy = "policy\t1\nscene\tconfig/xplanet.toml\nlive\ttrue\ntransport\tone-shot"
            self.write(
                "import json, pathlib, sys, tomllib\n"
                "args = sys.argv[1:]\n"
                f"if args in (['-version'], ['--version']): print({version!r})\n"
                f"elif args[0] == '--launcher-policy-v1': print({policy!r})\n"
                "else:\n"
                " assert args[0] == '--validate' and args[3] == '--project-root'\n"
                " layers = tomllib.loads(pathlib.Path(args[2]).read_text())['layers']\n"
                " kind, paths = next(iter(layers.items()))\n"
                " field = 'earth.marker_file' if kind == 'markers' else 'earth.arc_file'\n"
                " row = dict(code='missing_file', severity='error', field=field, path=paths[0])\n"
                " print(json.dumps(dict(schema_version=1, valid=False, diagnostics=[row])))\n"
                " raise SystemExit(1)"
            )
            renderer = self.binary
        reported = await diagnostic.probe(renderer)
        self.assertTrue(reported.raw.startswith("Xplanet 2.2.2 "), reported.raw)
        (self.root / "bin/xplanet2").symlink_to(renderer)
        env = {
            **os.environ,
            "HOME": str(self.root / "home"),
            "PATH": str(self.root / "bin") + ":" + os.environ["PATH"],
            "XPLANET_V2_MANAGED_BIN": str(renderer),
        }
        scene = self.root / "config/xplanet.toml"
        for layer, relative, label in (
            ("markers", "markers/storm", "marker"),
            ("arcs", "arcs/storm", "arc"),
        ):
            with self.subTest(layer=layer):
                scene.write_text(
                    'schema_version = 1\n[target]\nbody = "earth"\n'
                    '[camera]\nprojection = "orthographic"\n'
                    '[maps]\nday = "maps/day.png"\n[output]\nwidth = 64\nheight = 64\n'
                    f'[layers]\n{layer} = ["{relative}"]\n'
                )
                result = subprocess.run(
                    [str(entry), "diagnostics"], env=env, capture_output=True, text=True, timeout=25
                )
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("Renderer for next start", result.stdout)
                self.assertIn("same executable", result.stdout)
                self.assertIn("Scene: input issue", result.stdout)
                self.assertIn(
                    f"generated {label} overlay {relative} has not been published", result.stdout
                )
                self.assertNotIn("Version support: unknown", result.stdout)
                self.assertFalse((self.root / ".state").exists())
                self.assertFalse((self.root / relative).exists())
                if candidate and label == "arc":
                    output = self.root / "direct-arc.png"
                    direct = subprocess.run(
                        [
                            str(renderer),
                            "--scene",
                            str(scene),
                            "--project-root",
                            str(self.root),
                            "--output",
                            str(output),
                        ],
                        cwd=self.root,
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=20,
                    )
                    self.assertEqual(direct.returncode, 0, direct.stdout + direct.stderr)
                    self.assertIn("storm", direct.stderr)
                    self.assertTrue(output.read_bytes().startswith(b"\x89PNG"))

    @unittest.skipUnless(
        shutil.which("zsh"), "zsh desktop selection; core probe/cache tests remain portable"
    )
    async def test_selected_resolution_is_authoritative_and_invalid_selector_has_no_path_fallback(
        self,
    ):
        scripts = self.root / "scripts"
        scripts.mkdir()
        entry = scripts / "xplanet.sh"
        copy_launcher(entry)
        (self.root / "config").mkdir()
        (self.root / "config/xplanet.toml").write_text("schema_version = 1\n")
        (self.root / "config/desktop-v2.scene").write_text("invalid selector\n")
        # The usable renderer on PATH must not be reported for an invalid selection.
        (self.root / "bin").mkdir()
        write_renderer(self.root / "bin/xplanet2")
        env = os.environ | {"PATH": f"{self.root / 'bin'}{os.pathsep}{os.defpath}"}
        result = subprocess.run(
            [str(entry), "diagnostics"], env=env, capture_output=True, text=True, timeout=5
        )
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("TOML selection could not be verified", result.stderr)
        self.assertFalse((self.root / diagnostic.CACHE).exists())

    @unittest.skipUnless(shutil.which("zsh"), "dependency-free zsh help")
    async def test_shell_help_needs_no_interpreter_config_or_evidence(self):
        scripts = self.root / "scripts"
        scripts.mkdir()
        entry = scripts / "xplanet.sh"
        copy_launcher(entry)
        result = subprocess.run(
            [str(entry), "diagnostics", "--help"], capture_output=True, text=True, timeout=5
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("No renderer or Python", result.stdout)
        self.assertFalse((self.root / ".state").exists())
        self.assertFalse((self.root / "config").exists())
        empty = subprocess.run(
            [str(entry), "diagnostics", "--renderer", ""], capture_output=True, text=True, timeout=5
        )
        self.assertEqual(empty.returncode, 2)
        self.assertIn("absolute executable path", empty.stderr)

    async def test_cached_feature_controls_are_refused_and_formatter_escapes_untrusted_values(self):
        from dataclasses import replace

        report = await diagnostic.probe(self.binary)
        poisoned = replace(report, features=("PNG\x1b]0;not-a-title\x07",))
        diagnostic.store(self.root, poisoned)
        with self.assertRaisesRegex(ValueError, "support list"):
            diagnostic.load(self.root)
        with (
            patch(
                "sys.argv",
                ["diagnostic", "--root", str(self.root), "--renderer", str(self.binary), "--show"],
            ),
            contextlib.redirect_stdout(io.StringIO()) as output,
            contextlib.redirect_stderr(io.StringIO()) as errors,
        ):
            self.assertEqual(diagnostic.main(), 2)
        self.assertNotIn("\x1b", output.getvalue() + errors.getvalue())
        self.assertNotIn("\x07", output.getvalue() + errors.getvalue())
        text = "\n".join(poisoned.sections())
        self.assertNotIn("\x1b", text)
        self.assertNotIn("\x07", text)


class DiagnosticPresentationTests(unittest.TestCase):
    def test_tabs_are_readable_but_other_terminal_controls_stay_escaped(self):
        from configurator.resources import safe

        self.assertEqual(safe("\tPNG\n\tMac OS X"), "    PNG\n    Mac OS X")
        self.assertEqual(safe("bad\x1b[31m\r\x00"), r"bad\x1b[31m\r\x00")

    def test_file_identity_is_labeled_without_changing_precise_evidence(self):
        from configurator.resources import Capabilities

        stamp = (7, 42, 1048576, 1_000_000_001, 2_000_000_002)
        report = Capabilities(
            Path("/example/xplanet"), stamp, "reported", ("PNG",), "\tPNG", 4, "now"
        )
        text = "\n".join(report.sections())
        for value in (
            "Device: 7; inode: 42",
            "1,048,576 bytes (1.00 MiB)",
            "1970-01-01 00:00:01.000000001 UTC",
            "1970-01-01 00:00:02.000000002 UTC",
        ):
            self.assertIn(value, text)
        self.assertEqual(report.binary_identity, stamp)
        self.assertEqual(report.raw, "\tPNG")

    def test_unreasonable_cached_identity_does_not_crash_presentation(self):
        from configurator.resources import identity_summary

        for stamp in ((7, 42, 1 << 2000, 0, 0), (7, 42, -1, 0, 0)):
            self.assertEqual(identity_summary(stamp), "Recorded file identity: unavailable")
