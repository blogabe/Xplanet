"""Fixture-only launchd and foreground tests for the local warm mode."""

import json
import os
import plistlib
import shutil
import subprocess
import sys
import time
import unittest

from .support import prepare_fixture
from . import test_launcher_render


class DesktopTransportTests(unittest.TestCase):
    def setUp(self):
        self.fixture = prepare_fixture(self, test_launcher_render.LauncherRenderTests)
        self.root = self.fixture.root
        self.definition = self.root / "config/xp.def"
        self.original = self.definition.read_text()
        self.log = self.fixture.base / "helper.jsonl"
        self.helper = self.fixture.mock.with_name("xplanet-desktop")
        self.helper.write_text(
            "#!" + sys.executable + "\n"
            "import json, os, sys\n"
            "with open(os.environ['MOCK_HELPER_LOG'], 'a') as handle:\n"
            "    handle.write(json.dumps({'args': sys.argv[1:], "
            "'mode': os.environ.get('XPLANET_V2_WARM'), "
            "'watch': os.environ.get('XPLANET_V2_REFRESH_WATCH'), "
            "'motion': os.environ.get('XPLANET_V2_REFRESH_MOTION'), "
            "'placement': os.environ.get('XPLANET_V2_PLACEMENT'), "
            "'fit': os.environ.get('XPLANET_V2_CENTER_FIT'), "
            "'map_cache': os.environ.get('XPLANET_PREPARED_MAP_CACHE_DIR'), "
            "'definition_entry': os.environ.get('XPLANET_DESKTOP_TRANSPORT')}) + '\\n')\n"
            "if sys.argv[1:] == ['--capabilities']:\n"
            "    print(os.environ.get('MOCK_HELPER_CAPABILITIES', ''))\n"
            "    sys.exit(int(os.environ.get('MOCK_CAPABILITY_EXIT', '0')))\n"
            "if sys.argv[1:2] == ['--check-desktop']:\n"
            "    sys.exit(int(os.environ.get('MOCK_NATIVE_PREFLIGHT_EXIT', '0')))\n"
        )
        self.helper.chmod(0o700)
        self.fixture.environment["MOCK_HELPER_LOG"] = str(self.log)
        self.fixture.environment["MOCK_HELPER_CAPABILITIES"] = "Warm frame transport: 1\nDesktop native preflight: 1\nDesktop ready generation: 1"

    def write_mode(self, value, *, direct_export=False):
        text = self.original + f"XPLANET_DESKTOP_TRANSPORT={value}\n"
        if direct_export:
            text += "export XPLANET_V2_WARM=raw\n"
        self.definition.write_text(text)

    def foreground(self, **environment):
        return subprocess.run(
            ["/bin/zsh", "-f", str(self.root / "scripts/lib/xplanet/desktop.zsh")],
            cwd=self.root,
            env=self.fixture.environment | environment,
            capture_output=True,
            text=True,
            timeout=15,
        )

    def records(self):
        return (
            [json.loads(line) for line in self.log.read_text().splitlines()]
            if self.log.exists()
            else []
        )

    def test_default_skips_probe_and_drops_inherited_or_raw_opt_in(self):
        for specified in (False, True):
            with self.subTest(specified=specified):
                if specified:
                    self.write_mode("one-shot", direct_export=True)
                self.log.unlink(missing_ok=True)
                result = self.foreground(
                    XPLANET_V2_WARM="raw", XPLANET_DESKTOP_TRANSPORT="warm-rgbx",
                    XPLANET_V2_PLACEMENT="160x80+1+2", XPLANET_V2_CENTER_FIT="160x80",
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                (launch,) = self.records()
                self.assertEqual(
                    launch["args"][:6],
                    [
                        str(self.fixture.mock),
                        str(self.root),
                        "300",
                        "120",
                        "0",
                        "--",
                    ],
                )
                self.assertIsNone(launch["mode"])
                self.assertIsNone(launch["placement"])
                self.assertIsNone(launch["fit"])
                self.assertIsNone(launch["definition_entry"])

    def test_valid_local_settings_use_exactly_the_adjacent_helpers_protocol(self):
        rogue = self.fixture.desktop_bin / "xplanet-desktop"
        rogue.write_text('#!/bin/sh\nprintf "wrong helper" >&2\nexit 5\n')
        rogue.chmod(0o700)
        for configured, expected in (("warm-png", "1"), ("warm-rgbx", "raw")):
            with self.subTest(configured=configured):
                self.write_mode(configured, direct_export=True)
                self.log.unlink(missing_ok=True)
                result = self.foreground(
                    XPLANET_V2_WARM="neither", XPLANET_DESKTOP_TRANSPORT="one-shot"
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                probe, launch = self.records()
                self.assertEqual(probe["args"], ["--capabilities"])
                self.assertIsNone(probe["mode"])
                self.assertIsNone(launch["definition_entry"])
                self.assertEqual(launch["mode"], expected)
                self.assertIn("-projection=lambert", launch["args"])
                self.assertNotIn("wrong helper", result.stderr)

    def test_unsupported_or_failed_capability_probe_falls_back_without_env(self):
        self.write_mode("warm-png", direct_export=True)
        for capabilities, status in (
            ("", "0"),
            ("Warm frame transport: 10", "0"),
            (" prefix Warm frame transport: 1", "0"),
            ("Warm frame transport: 1", "2"),
        ):
            with self.subTest(capabilities=capabilities, status=status):
                self.log.unlink(missing_ok=True)
                result = self.foreground(
                    MOCK_HELPER_CAPABILITIES=capabilities, MOCK_CAPABILITY_EXIT=status
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("using one-shot PNG", result.stderr)
                probe, launch = self.records()
                self.assertIsNone(probe["mode"])
                self.assertIsNone(launch["mode"])

    def test_opt_in_requires_owned_nonlinked_and_not_group_writable_definition(self):
        self.write_mode("warm-rgbx")
        outside = self.fixture.base / "separate-xp.def"
        self.definition.rename(outside)
        self.definition.symlink_to(outside)
        result = self.foreground()
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("without symlinks", result.stderr)
        self.assertEqual(self.records(), [])
        self.definition.unlink()
        outside.rename(self.definition)
        self.definition.chmod(0o664)
        result = self.foreground()
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("not writable by group", result.stderr)
        self.assertEqual(self.records(), [])
        self.assertEqual(self.definition.stat().st_mode & 0o777, 0o664)
        self.write_mode("one-shot")
        self.assertEqual(self.foreground().returncode, 0)

    def test_invalid_setting_is_rejected_before_restarting_owned_job(self):
        self.write_mode("warm-png")
        first = self.fixture.invoke("start")
        self.assertEqual(first.returncode, 0, first.stderr)
        launchctl = self.fixture.desktop_bin / "launchctl.json"
        plist = self.fixture.base / "Library/LaunchAgents/local.xplanet.desktop.plist"
        saved = launchctl.read_bytes(), plist.read_bytes(), plist.stat().st_ino
        document = plistlib.loads(saved[1])
        self.assertEqual(
            document["ProgramArguments"],
            [
                "/bin/zsh",
                str(self.root / "scripts/lib/xplanet/desktop.zsh"),
            ],
        )
        self.assertNotIn("EnvironmentVariables", document)
        self.assertEqual([row["mode"] for row in self.records()], [None, "1"])
        self.write_mode("bad-variable")
        result = self.fixture.invoke("restart")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("XPLANET_DESKTOP_TRANSPORT must be", result.stderr)
        self.assertEqual((launchctl.read_bytes(), plist.read_bytes(), plist.stat().st_ino), saved)
        self.assertEqual([row["mode"] for row in self.records()], [None, "1"])

    def test_refresh_watch_is_explicit_and_probes_only_the_paired_helper(self):
        ignored = self.foreground(
            XPLANET_DESKTOP_REFRESH_WATCH="injected.png",
            XPLANET_V2_REFRESH_WATCH="injected.png",
            XPLANET_V2_REFRESH_MOTION="1",
        )
        self.assertEqual(ignored.returncode, 0, ignored.stderr)
        (launch,) = self.records()
        self.assertIsNone(launch["watch"])
        self.assertIsNone(launch["motion"])
        self.log.unlink()
        self.definition.write_text(
            self.original + "XPLANET_DESKTOP_TRANSPORT=warm-png\n"
            "XPLANET_DESKTOP_REFRESH_WATCH='images/earth.png\nimages/cloud.jpg'\n"
        )
        result = self.foreground(
            MOCK_HELPER_CAPABILITIES="Warm frame transport: 1\nAsset refresh watch: 1"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        probe, launch = self.records()
        self.assertEqual(probe["args"], ["--capabilities"])
        self.assertIsNone(probe["watch"])
        self.assertEqual(launch["watch"], "images/earth.png\nimages/cloud.jpg")
        self.assertEqual(launch["mode"], "1")
        self.assertIsNone(launch["motion"])
        self.log.unlink()
        old = self.foreground()
        self.assertEqual(old.returncode, 0, old.stderr)
        self.assertIn("using the fixed refresh interval", old.stderr)
        self.assertIsNone(self.records()[-1]["watch"])

    def test_launcher_toml_watch_entries_reach_the_helper_one_per_line(self):
        self.prepare_v2(
            "scene\tconfig/xplanet.toml\nlive\ttrue\ntransport\tone-shot\n"
            "watch\timages/earth.png\nwatch\timages/cloud.jpg\n"
        )
        (self.root / "config/xplanet.toml").write_text("fixture")
        result = self.foreground(MOCK_HELPER_CAPABILITIES="Asset refresh watch: 1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.records()[-1]["watch"], "images/earth.png\nimages/cloud.jpg")

    def test_unsafe_watch_is_refused_before_the_helper_is_run(self):
        folder = self.root / "images"
        folder.mkdir(exist_ok=True)
        outside = self.fixture.base / "outside.png"
        outside.write_bytes(b"outside")
        (folder / "outside.png").symlink_to(outside)
        for path in ("../outside.png", "/tmp/anything", "images//earth.png", "images/outside.png"):
            with self.subTest(path=path):
                self.definition.write_text(
                    self.original + f"XPLANET_DESKTOP_REFRESH_WATCH='{path}'\n"
                )
                result = self.foreground()
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("XPLANET_DESKTOP_REFRESH_WATCH", result.stderr)
                self.assertEqual(self.records(), [])


    def prepare_v2(self, rows=None):
        self.package = self.fixture.desktop_bin / "xplanet2"
        # Isolate fixtures from a real Homebrew xplanet2 on the test host.
        # Unbound policy discovery prefers fixed package paths over PATH.
        self.fixture.environment["XPLANET_V2_MANAGED_BIN"] = str(self.package)
        self.v2_calls = self.fixture.base / "v2.jsonl"
        self.fixture.environment["MOCK_V2_CALLS"] = str(self.v2_calls)
        self.fixture.environment["MOCK_V2_ROWS"] = rows or (
            "scene\tconfig/xplanet.toml\nlive\ttrue\ntransport\twarm-png\n"
        )
        self.fixture.environment["MOCK_V2_CAPABILITIES"] = "Authored frame worker: 1"
        self.package.write_text(
            "#!" + sys.executable + "\n"
            "import json, os, sys\n"
            "args = sys.argv[1:]\n"
            "with open(os.environ['MOCK_V2_CALLS'], 'a') as stream:\n"
            "    stream.write(json.dumps(args) + '\\n')\n"
            "if args == ['-version']:\n"
            "    print(os.environ.get('MOCK_V2_VERSION', 'Xplanet 2.2.4 (Rust renderer; TOML runtime)'))\n"
            "    print('Frame pipe: 1')\n"
            "    print(os.environ['MOCK_V2_CAPABILITIES'])\n"
            "elif args[0] == '--launcher-policy-v1':\n"
            "    print(os.environ.get('MOCK_V2_HEADER', 'policy\\t1')); print(os.environ['MOCK_V2_ROWS'], end='')\n"
            "elif args[0] == '--scene-size':\n"
            "    print(os.environ.get('MOCK_V2_SCENE_SIZE', '3240x1620'))\n"
            "elif args[0] == '--frame-pipe':\n"
            "    if os.environ.get('MOCK_V2_EMPTY_FRAME') != 'yes': print('fake frame')\n"
            "    sys.exit(int(os.environ.get('MOCK_V2_RENDER_EXIT', '0')))\n"
            "elif args[0] != '--validate':\n"
            "    sys.exit(1)\n"
        )
        self.package.chmod(0o700)
        shutil.copy2(self.helper, self.package.with_name("xplanet-desktop"))

    def v2_argv(self):
        return (
            [json.loads(line) for line in self.v2_calls.read_text().splitlines()]
            if self.v2_calls.exists()
            else []
        )

    def invoke_with_args(self, *args, **environment):
        return subprocess.run(
            [str(self.fixture.wrapper), *args],
            cwd=self.fixture.base,
            env=self.fixture.environment | environment,
            capture_output=True,
            text=True,
            timeout=15,
        )

    def test_path_only_v2_package_never_changes_legacy_preview_or_jobs(self):
        self.prepare_v2()
        result = self.invoke_with_args("preview")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("xp.conf", self.fixture.capture.read_text())
        self.assertEqual(self.v2_argv(), [])
        self.assertFalse((self.root / ".state/xplanet/renderer.path").exists())
        result = self.invoke_with_args("--v2-renderer-path")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("not opted", result.stderr)

    def test_start_binds_path_once_and_job_uses_minimal_path_without_second_decode(self):
        self.prepare_v2()
        (self.root / "config/xplanet.toml").write_text("fixture")
        self.definition.write_text("print -u2 'legacy load'; exit 99\n")
        result = self.invoke_with_args("start")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("legacy load", result.stderr)
        self.assertEqual(
            [args[0] for args in self.v2_argv()].count("--validate"),
            1,
            self.v2_argv(),
        )
        trial = [
            "--frame-pipe", "64x64", "--scene", str(self.root / "config/xplanet.toml"),
            "--project-root", str(self.root), "--live",
        ]
        self.assertEqual(self.v2_argv().count(trial), 1)
        # Even a caller with the default launchd PATH resolves the same
        # complete executable path. The desktop fixture isn't a real GUI.
        self.log.unlink()
        result = self.foreground(PATH="/usr/bin:/bin:/usr/sbin:/sbin", XPLANET_V2_MANAGED_BIN="")
        self.assertEqual(result.returncode, 0, result.stderr)
        probe, launch = self.records()
        self.assertEqual(probe["args"], ["--capabilities"])
        self.assertEqual(launch["mode"], "1")
        self.assertEqual(launch["args"][0], str(self.package))
        self.assertEqual(
            [args[0] for args in self.v2_argv()].count("--validate"),
            1,
        )
        self.assertEqual(self.v2_argv().count(trial), 1)
        binding = self.root / ".state/xplanet/renderer.path"
        self.assertEqual(binding.read_text(), str(self.package) + "\n")
        self.assertEqual(binding.stat().st_mode & 0o777, 0o600)
        result = self.invoke_with_args(
            "--v2-renderer-path", PATH="/usr/bin:/bin:/usr/sbin:/sbin"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(self.package))

    def test_restart_preserves_running_job_when_validated_scene_does_not_render(self):
        self.prepare_v2()
        (self.root / "config/xplanet.toml").write_text("fixture")
        first = self.invoke_with_args("start")
        self.assertEqual(first.returncode, 0, first.stderr)
        job = self.fixture.desktop_bin / "launchctl.json"
        plist = self.fixture.base / "Library/LaunchAgents/local.xplanet.desktop.plist"
        binding = self.root / ".state/xplanet/renderer.path"
        prior = tuple((path.read_bytes(), path.stat().st_ino) for path in (job, plist, binding))
        self.v2_calls.unlink()

        for capabilities, status, reason in (
            ("Desktop native preflight: 10", None, "cannot preflight native displays"),
            ("Desktop native preflight: 1", "17", "did not render at native display sizes"),
        ):
            with self.subTest(capabilities=capabilities):
                self.log.unlink(missing_ok=True)
                self.v2_calls.unlink(missing_ok=True)
                refused = self.invoke_with_args(
                    "restart", MOCK_HELPER_CAPABILITIES=capabilities,
                    MOCK_NATIVE_PREFLIGHT_EXIT=status or "0",
                )
                self.assertEqual(refused.returncode, 2, refused.stderr)
                self.assertIn(reason, refused.stderr)
                self.assertIn("desktop job was left unchanged", refused.stderr)
                self.assertEqual(
                    tuple((path.read_bytes(), path.stat().st_ino) for path in (job, plist, binding)), prior
                )
                self.assertEqual(
                    [args[0] for args in self.v2_argv() if args[0] in ("--validate", "--frame-pipe")],
                    ["--validate"],
                )
                if status:
                    preflight = self.records()[-1]
                    self.assertEqual(preflight["args"][:7], [
                        "--check-desktop", str(self.package), str(self.root), "300", "30", "1", "--",
                    ])
                    self.assertEqual(preflight["args"][-5:], [
                        "--scene", str(self.root / "config/xplanet.toml"), "--project-root", str(self.root), "--live",
                    ])
                else:
                    self.assertEqual([row["args"] for row in self.records()], [["--capabilities"]])

    def test_two_slot_handoff_preserves_incumbent_after_first_batch_failure(self):
        self.prepare_v2()
        (self.root / "config/xplanet.toml").write_text("fixture")
        trace = self.fixture.base / "launchctl.trace"
        settings = {"MOCK_LAUNCHCTL_TRACE": str(trace)}
        first = self.invoke_with_args("start", **settings)
        self.assertEqual(first.returncode, 0, first.stderr)
        base = self.fixture.desktop_bin / "launchctl.json"
        alt = self.fixture.desktop_bin / "launchctl.alt.json"
        agents = self.fixture.base / "Library/LaunchAgents"
        base_plist = agents / "local.xplanet.desktop.plist"
        alt_plist = agents / "local.xplanet.desktop.alt.plist"
        before = base.read_bytes()
        trace.unlink()
        refused = self.invoke_with_args("restart", **settings, MOCK_READY_MODE="fail")
        self.assertEqual(refused.returncode, 2, refused.stderr)
        self.assertIn("left running", refused.stderr)
        self.assertEqual(base.read_bytes(), before)
        self.assertFalse(alt.exists())
        self.assertFalse(alt_plist.exists())
        stopped = [line.split()[-1] for line in trace.read_text().splitlines() if line.startswith("bootout ")]
        self.assertEqual(len(stopped), 1)
        self.assertTrue(stopped[0].endswith("/local.xplanet.desktop.alt"))

        trace.unlink()
        changed = self.invoke_with_args("restart", **settings, MOCK_READY_MODE="incumbent-moved")
        self.assertEqual(changed.returncode, 2, changed.stderr)
        self.assertIn("incumbent ownership or process changed", changed.stderr)
        self.assertTrue(base.exists())
        self.assertFalse(alt.exists())
        self.assertFalse(alt_plist.exists())
        self.assertFalse(any(line.endswith("/local.xplanet.desktop") and line.startswith("bootout ")
                             for line in trace.read_text().splitlines()))
        base.write_bytes(before)

        trace.unlink()
        handed = self.invoke_with_args("restart", **settings)
        self.assertEqual(handed.returncode, 0, handed.stderr)
        self.assertFalse(base.exists())
        self.assertTrue(alt.exists())
        self.assertTrue(alt_plist.exists())
        self.assertFalse(base_plist.exists())
        calls = trace.read_text().splitlines()
        kick = next(i for i, line in enumerate(calls) if line.startswith("kickstart "))
        bootout = next(i for i, line in enumerate(calls) if line.startswith("bootout "))
        self.assertLess(kick, bootout)
        self.assertTrue(calls[kick].endswith("/local.xplanet.desktop.alt"))
        self.assertTrue(calls[bootout].endswith("/local.xplanet.desktop"))

        health = self.invoke_with_args("health", "--desktop")
        self.assertEqual(health.returncode, 0, health.stderr)
        self.assertIn("Desktop: displaying", health.stdout)
        swapped_back = self.invoke_with_args("restart", **settings)
        self.assertEqual(swapped_back.returncode, 0, swapped_back.stderr)
        self.assertTrue(base.exists())
        self.assertFalse(alt.exists())
        self.assertFalse(alt_plist.exists())
        # Simulate a new GUI session auto-registering persisted LaunchAgents.
        base.unlink()
        for slot_file, state_file in ((base_plist, base), (alt_plist, alt)):
            if slot_file.exists():
                doc = plistlib.loads(slot_file.read_bytes())
                state_file.write_text(json.dumps({**doc, "_path": str(slot_file)}))
        after_login = self.invoke_with_args("start", **settings)
        self.assertEqual(after_login.returncode, 0, after_login.stderr)
        self.assertTrue(json.loads(base.read_text())["_running"])
        stopped = self.invoke_with_args("stop", **settings)
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        self.assertFalse(base.exists())

    def test_refused_bootstrap_retires_only_the_unchanged_candidate(self):
        self.prepare_v2()
        (self.root / "config/xplanet.toml").write_text("fixture")
        first = self.invoke_with_args("start")
        self.assertEqual(first.returncode, 0, first.stderr)
        agents = self.fixture.base / "Library/LaunchAgents"
        incumbent_plist = agents / "local.xplanet.desktop.plist"
        candidate_plist = agents / "local.xplanet.desktop.alt.plist"
        incumbent_state = self.fixture.desktop_bin / "launchctl.json"
        candidate_state = self.fixture.desktop_bin / "launchctl.alt.json"
        old_checkout = self.fixture.base / "prior-checkout"
        old_checkout.mkdir()
        # Simulate a recognized incumbent launched from a different checkout.
        doc = plistlib.loads(incumbent_plist.read_bytes())
        for key in ("WorkingDirectory", "StandardOutPath", "StandardErrorPath"):
            doc[key] = doc[key].replace(str(self.root), str(old_checkout), 1)
        doc["ProgramArguments"][1] = doc["ProgramArguments"][1].replace(
            str(self.root), str(old_checkout), 1
        )
        incumbent_plist.write_bytes(plistlib.dumps(doc))
        incumbent_state.write_text(json.dumps(
            {**doc, "_path": str(incumbent_plist), "_running": True}
        ))
        before = [p.read_bytes() for p in (incumbent_plist, incumbent_state)]
        trace = self.fixture.base / "launchctl.trace"
        for mode in ("refuse", "replace"):
            with self.subTest(mode=mode):
                trace.unlink(missing_ok=True)
                result = self.invoke_with_args(
                    "restart", MOCK_ALT_BOOTSTRAP_REFUSAL=mode,
                    MOCK_LAUNCHCTL_TRACE=str(trace),
                )
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("replacement registration failed", result.stderr)
                self.assertEqual([p.read_bytes() for p in (incumbent_plist, incumbent_state)], before)
                self.assertFalse(candidate_state.exists())
                self.assertEqual(candidate_plist.exists(), mode == "replace", (result.stderr, trace.read_text()))
                calls = trace.read_text().splitlines()
                self.assertTrue(any(line.startswith("bootstrap ") for line in calls))
                self.assertFalse(any(line.startswith(("bootout ", "kickstart ")) for line in calls))

    def test_live_overlay_handoff_accepts_the_actual_presenter_renderer(self):
        (self.root / "config/xplanet.toml").write_text("fixture")
        config = self.root / "config/totalmarker.toml"
        # Use the shipped settings probe, not a second copy of its logic.
        from .support import PROJECT
        shutil.copy2(PROJECT / "scripts/run-totalmarker", self.root / "scripts/run-totalmarker")
        shutil.copytree(PROJECT / "scripts/totalmarker", self.root / "scripts/totalmarker")
        self.fixture.environment["TOTALMARKER_PYTHON"] = sys.executable
        self.prepare_v2("scene\tconfig/xplanet.toml\nlive\ttrue\ntransport\tone-shot\n")
        first = self.invoke_with_args("start")
        self.assertEqual(first.returncode, 0, first.stderr)
        base = self.fixture.desktop_bin / "launchctl.json"
        alt = self.fixture.desktop_bin / "launchctl.alt.json"
        wrapper = self.root / "scripts/lib/xplanet/santa-renderer"

        for santa, meteors, warm, active, retired, renderer in (
            (True, False, False, alt, base, wrapper),
            (False, True, False, base, alt, wrapper),
            (False, False, False, alt, base, self.package),
            (True, False, True, base, alt, self.package),
        ):
            with self.subTest(santa=santa, meteors=meteors, warm=warm):
                config.write_text(
                    f"[santa]\nenabled = {str(santa).lower()}\n"
                    f"[meteor_showers]\nenabled = {str(meteors).lower()}\n"
                )
                if warm:
                    self.fixture.environment["MOCK_V2_ROWS"] = (
                        "scene\tconfig/xplanet.toml\nlive\ttrue\ntransport\twarm-png\n"
                    )
                    self.fixture.environment["MOCK_HELPER_CAPABILITIES"] += "\nWarm frame transport: 1"
                restarted = self.invoke_with_args("restart", MOCK_READY_USE_HELPER_RENDERER="1")
                self.assertEqual(restarted.returncode, 0, restarted.stderr)
                self.assertEqual(self.records()[-1]["args"][0], str(renderer))
                self.assertTrue(active.exists())
                self.assertFalse(retired.exists())
        stopped = self.invoke_with_args("stop")
        self.assertEqual(stopped.returncode, 0, stopped.stderr)

    def test_handoff_saves_binding_for_launchd_environment(self):
        self.prepare_v2()
        (self.root / "config/xplanet.toml").write_text("fixture")
        first = self.invoke_with_args("start")
        self.assertEqual(first.returncode, 0, first.stderr)
        binding = self.root / ".state/xplanet/renderer.path"
        binding.unlink()
        handed = self.invoke_with_args("restart")
        self.assertEqual(handed.returncode, 0, handed.stderr)
        self.assertTrue(binding.is_file(), "restart must bind the selected renderer for launchd")
        self.assertEqual(binding.read_text(), str(self.package) + "\n")
        self.assertEqual(binding.stat().st_mode & 0o777, 0o600)

    def test_explicit_stop_waits_for_the_handoff_lifecycle_lock(self):
        self.prepare_v2()
        (self.root / "config/xplanet.toml").write_text("fixture")
        first = self.invoke_with_args("start")
        self.assertEqual(first.returncode, 0, first.stderr)
        trace = self.fixture.base / "launchctl.trace"
        settings = {"MOCK_LAUNCHCTL_TRACE": str(trace)}
        base = self.fixture.desktop_bin / "launchctl.json"
        alt = self.fixture.desktop_bin / "launchctl.alt.json"
        pending = subprocess.Popen(
            [str(self.fixture.wrapper), "restart"], cwd=self.fixture.base,
            env=self.fixture.environment | settings | {"MOCK_READY_MODE": "delayed"},
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            deadline = time.monotonic() + 10
            while not alt.exists() and pending.poll() is None and time.monotonic() < deadline:
                time.sleep(0.025)
            self.assertTrue(alt.exists(), "restart did not register its candidate in time")
            stopped = self.invoke_with_args("stop", **settings)
            self.assertEqual(stopped.returncode, 0, stopped.stderr)
            _, err = pending.communicate(timeout=10)
            self.assertEqual(pending.returncode, 0, err)
        finally:
            if pending.poll() is None:
                pending.terminate()
                pending.communicate(timeout=10)
        self.assertFalse(base.exists())
        self.assertFalse(alt.exists())
        retired = [line.split()[-1].split("/")[-1] for line in trace.read_text().splitlines()
                   if line.startswith("bootout ")]
        self.assertEqual(retired, ["local.xplanet.desktop", "local.xplanet.desktop.alt"])

    def test_desktop_handoff_rejects_wrong_generation_or_renderer_without_stopping_old(self):
        self.prepare_v2()
        (self.root / "config/xplanet.toml").write_text("fixture")
        first = self.invoke_with_args("start")
        self.assertEqual(first.returncode, 0, first.stderr)
        base = self.fixture.desktop_bin / "launchctl.json"
        before = base.read_bytes()
        script = r"""
set -u
project_root=$PWD
script_dir=$PWD/scripts
source scripts/lib/xplanet/display.zsh || exit 1
fail() { print -ru2 -- "$*"; exit 2; }
desktop_label=local.xplanet.desktop
desktop_agent_paths read
info=$(launchctl print "$desktop_domain/$desktop_label") || exit 3
desktop_job_owned "$info" || exit 4
incumbent_root="$REPLY"
local -a desktop_args
desktop_command
desktop_bind_layer
desktop_handoff_transaction "$desktop_label" "$info" "$incumbent_root" 1
"""
        for mode in ("wrong-token", "wrong-renderer"):
            with self.subTest(mode=mode):
                tried = subprocess.run(
                    ["/bin/zsh", "-fc", script], cwd=self.root,
                    env=self.fixture.environment | {"MOCK_READY_MODE": mode},
                    capture_output=True, text=True, timeout=10,
                )
                self.assertEqual(tried.returncode, 2, tried.stderr)
                self.assertIn("did not acknowledge a complete first frame batch", tried.stderr)
                self.assertEqual(base.read_bytes(), before)
                self.assertFalse((self.fixture.desktop_bin / "launchctl.alt.json").exists())

    def test_desktop_trial_render_checks_child_deadline(self):
        # Use the real timeout and job handling with a short budget, without
        # calling any desktop service or mocking the shell's timer.
        pid_file = self.fixture.base / "renderer.pid"
        sleeper = self.fixture.base / "renderer-sleeper"
        sleeper.write_text('#!/bin/sh\nprintf "%s\\n" "$$" > "$3"\nexec /bin/sleep 25\n')
        sleeper.chmod(0o700)
        script = """
project_root=$PWD
script_dir=$PWD/scripts
source scripts/lib/xplanet/display.zsh || exit 1
fail() { print -ru2 -- "$*"; exit 2; }
XPLANET_BIN=$1
desktop_trial_frame 1 "$2"
"""
        result = subprocess.run(
            ["/bin/zsh", "-fc", script, "preflight", str(sleeper), str(pid_file)],
            cwd=self.root,
            env=self.fixture.environment,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 124, result.stderr)
        with self.assertRaises(ProcessLookupError):
            os.kill(int(pid_file.read_text()), 0)

    def test_v2_placement_uses_scene_size_and_verified_helper(self):
        self.prepare_v2("scene\tconfig/xplanet.toml\nlive\ttrue\nplacement\t+300+0\n")
        (self.root / "config/xplanet.toml").write_text("fixture")
        result = self.foreground(
            XPLANET_V2_PLACEMENT="160x80-0-0",
            MOCK_HELPER_CAPABILITIES="Desktop placement: 1",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        probe, launch = self.records()
        self.assertIsNone(probe["placement"])
        self.assertEqual(launch["placement"], "3240x1620+300+0")
        self.assertIn(
            [
                "--scene-size",
                str(self.root / "config/xplanet.toml"),
                "--project-root",
                str(self.root),
            ],
            self.v2_argv(),
        )

    def test_v2_stock_scene_is_read_only_at_the_selected_package_root(self):
        self.prepare_v2("scene\tstock\nlive\ttrue\n")
        (self.root / "config/launcher.toml").write_text("fixture")
        self.definition.write_text("print -u2 'legacy load'; exit 99\n")
        stock = self.package.parent.parent / "share/xplanet"
        stock.mkdir(parents=True)
        default_scene = stock / "default.scene.toml"
        default_scene.write_text("fixture")
        result = self.invoke_with_args("preview")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(
            ["--frame-pipe", "scene", "--scene", str(default_scene),
             "--project-root", str(stock), "--live"],
            self.v2_argv(),
        )
        self.assertEqual(list(stock.iterdir()), [default_scene])
        default_scene.unlink()
        result = self.invoke_with_args("preview")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("has no regular stock scene", result.stderr)

    def test_v2_placement_refuses_missing_capability_before_restart(self):
        self.prepare_v2("scene\tconfig/xplanet.toml\nlive\ttrue\nplacement\t+300+0\n")
        (self.root / "config/xplanet.toml").write_text("fixture")
        result = self.invoke_with_args("restart")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("does not support desktop placement", result.stderr)
        self.assertEqual([row["args"] for row in self.records()], [["--capabilities"]])
        self.assertNotIn("--scene-size", [row[0] for row in self.v2_argv()])

    def test_map_cache_is_private_and_only_for_one_shot_toml_frames(self):
        inherited = {"XPLANET_PREPARED_MAP_CACHE_DIR": str(self.root)}
        caches = self.fixture.base / "Library/Caches"
        cache = caches.resolve() / "xplanet/prepared-maps"

        def launch(rows=None):
            self.log.unlink(missing_ok=True)
            settings = {"MOCK_V2_ROWS": rows} if rows else {}
            result = self.foreground(**inherited, **settings)
            self.assertEqual(result.returncode, 0, result.stderr)
            return self.records()[-1]["map_cache"]

        # The legacy renderer path never opts in, even through its caller.
        caches.mkdir(parents=True, exist_ok=True)
        self.assertIsNone(launch())
        self.assertFalse(cache.exists())

        one_shot = "scene\tconfig/xplanet.toml\nlive\ttrue\ntransport\tone-shot\n"
        self.prepare_v2(one_shot)
        (self.root / "config/launcher.toml").write_text("fixture")
        (self.root / "config/xplanet.toml").write_text("fixture")
        for rows in (
            one_shot.replace("one-shot", "warm-png"),
            one_shot + "reactive\tpolicy.toml\n",
        ):
            with self.subTest(rows=rows):
                (self.root / "policy.toml").write_text("fixture")
                self.assertIsNone(launch(rows))
                self.assertFalse(cache.exists())

        self.assertEqual(launch(), str(cache))
        self.assertEqual(cache.stat().st_mode & 0o777, 0o700)
        self.assertEqual(launch(), str(cache))

        # Existing directories are checked, never repaired.
        for path, mode in ((cache, 0o750), (cache.parent, 0o775), (caches, 0o777)):
            with self.subTest(path=path.name):
                original = path.stat().st_mode & 0o777
                path.chmod(mode)
                self.assertIsNone(launch())
                self.assertEqual(path.stat().st_mode & 0o777, mode)
                path.chmod(original)
        self.assertEqual(launch(), str(cache))
        if sys.platform == "darwin":  # ACLs grant access that mode bits hide.
            for path, entry, enabled in (
                (cache, "everyone allow list,search,readattr", False),
                (cache.parent, "everyone allow write,delete_child", False),
                (caches, "everyone allow write,delete_child", False),
                (caches, "everyone deny delete", True),
            ):
                with self.subTest(path=path.name, entry=entry):
                    subprocess.run(["/bin/chmod", "+a", entry, path], check=True)
                    self.assertEqual(launch(), str(cache) if enabled else None)
                    subprocess.run(["/bin/chmod", "-N", path], check=True)
            self.assertEqual(launch(), str(cache))

        # A file in its place is the documented off switch; links are refused.
        cache.rmdir()
        cache.touch()
        self.assertIsNone(launch())
        cache.unlink()
        cache.symlink_to(self.root, target_is_directory=True)
        self.assertIsNone(launch())
        cache.unlink()
        cache.parent.rmdir()
        cache.parent.symlink_to(self.root, target_is_directory=True)
        self.assertIsNone(launch())
        self.assertFalse((self.root / "prepared-maps").exists())
        cache.parent.unlink()
        cache.parent.touch()  # The cache directory cannot be created.
        self.assertIsNone(launch())
        cache.parent.unlink()
        caches.rmdir()
        self.assertIsNone(launch())
        self.assertFalse(caches.exists())

    def test_center_fit_uses_authored_dimensions_and_disables_warm_transport(self):
        rows = "scene\tconfig/xplanet.toml\nlive\ttrue\nfit\tcontain\ntransport\twarm-rgbx\n"
        self.prepare_v2(rows)
        (self.root / "config/xplanet.toml").write_text("fixture")
        settings = {
            "MOCK_HELPER_CAPABILITIES": "Desktop centered fit: 1\nWarm frame transport: 1",
            "MOCK_V2_CAPABILITIES": "Display label scale: 1",
        }
        result = self.foreground(**settings, XPLANET_V2_CENTER_FIT="42x43")
        self.assertEqual(result.returncode, 0, result.stderr)
        probe, launch = self.records()
        self.assertEqual(probe["args"], ["--capabilities"])
        self.assertIsNone(probe["fit"])
        self.assertEqual(launch["fit"], "3240x1620")
        self.assertIsNone(launch["mode"])
        self.assertIsNone(launch["placement"])
        self.assertNotIn("--display-label-scale", launch["args"])

        result = self.invoke_with_args("preview", **settings)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.v2_argv()[-1][:2], ["--frame-pipe", "scene"])
        self.assertNotIn("--display-label-scale", self.v2_argv()[-1])

    def test_center_fit_preflight_checks_capabilities_and_trial_before_restart(self):
        self.prepare_v2("scene\tconfig/xplanet.toml\nlive\ttrue\n")
        (self.root / "config/xplanet.toml").write_text("fixture")
        first = self.invoke_with_args("start")
        self.assertEqual(first.returncode, 0, first.stderr)
        job = self.fixture.desktop_bin / "launchctl.json"
        plist = self.fixture.base / "Library/LaunchAgents/local.xplanet.desktop.plist"
        saved = job.read_bytes(), plist.read_bytes(), plist.stat().st_ino
        rows = "scene\tconfig/xplanet.toml\nlive\ttrue\nfit\tcontain\n"
        for helper, renderer, reason in (
            ("Desktop centered fit: 10", "Display label scale: 1", "does not support centered fit"),
            ("Desktop centered fit: 1", "Display label scale: 10", "does not support centered-fit label scaling"),
            ("Desktop centered fit: 1\nDesktop native preflight: 1", "Display label scale: 1",
             "did not render at native display sizes"),
        ):
            result = self.invoke_with_args(
                "restart", MOCK_V2_ROWS=rows, MOCK_HELPER_CAPABILITIES=helper,
                MOCK_V2_CAPABILITIES=renderer, MOCK_NATIVE_PREFLIGHT_EXIT="17",
            )
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn(reason, result.stderr)
            self.assertEqual((job.read_bytes(), plist.read_bytes(), plist.stat().st_ino), saved)
        self.assertEqual(self.records()[-1]["args"][0], "--check-desktop")
        self.assertEqual(self.records()[-1]["fit"], "3240x1620")
        self.assertNotIn("--frame-pipe", [args[0] for args in self.v2_argv()[-3:]])


    def test_v2_preview_follows_reactive_policy_and_keeps_last_success_on_failure(self):
        self.prepare_v2(
            "scene\tconfig/xplanet.toml\nlive\ttrue\nreactive\tpolicy.toml\n"
            "transport\twarm-rgbx\n"
        )
        (self.root / "config/launcher.toml").write_text("fixture")
        policy = self.root / "policy.toml"
        policy.write_text("fixture")
        self.definition.write_text("print -u2 'legacy load'; exit 99\n")
        at = "2026-12-05T01:02:03Z"
        result = self.invoke_with_args("preview", "--at", at)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("legacy load", result.stderr)
        self.assertEqual(
            self.v2_argv()[-1],
            ["--frame-pipe", "scene", "--reactive", str(policy), "--at", at],
        )
        out = self.root / "output/preview/earth-manual.png"
        self.assertEqual(out.read_text(), "fake frame\n")
        result = self.invoke_with_args("preview", MOCK_V2_RENDER_EXIT="17")
        self.assertEqual(result.returncode, 17, result.stderr)
        self.assertEqual(out.read_text(), "fake frame\n")
        empty = self.invoke_with_args("preview", MOCK_V2_EMPTY_FRAME="yes")
        self.assertEqual(empty.returncode, 2, empty.stderr)
        self.assertIn("empty frame", empty.stderr)
        self.assertEqual(out.read_text(), "fake frame\n")
        self.assertEqual(list(out.parent.glob(".frame.*")), [])
        self.assertFalse((self.root / "config/xplanet.toml").exists())
        result = self.foreground()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNone(self.records()[-1]["mode"])
        self.assertIn("reactive scenes currently use one-shot", result.stderr)

    def test_v2_frame_worker_must_be_advertised_by_the_selected_renderer(self):
        self.prepare_v2()
        (self.root / "config/xplanet.toml").write_text("fixture")
        result = self.foreground(MOCK_V2_CAPABILITIES="Authored frame worker: 10")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNone(self.records()[-1]["mode"])
        self.assertIn("using one-shot PNG", result.stderr)

    def test_selected_toml_lifecycle_never_needs_configurator_python(self):
        from .configurator.test_toml_handoff import BASE, fixture_renderer

        self.prepare_v2()
        fixture_renderer(self.package)
        (self.root / "config/xplanet.toml").write_text(BASE)
        scene = self.root / "config/reviewed.toml"
        scene.write_text(BASE.replace("width = 64", "width = 96"))
        receipt = subprocess.run(
            [str(self.package), "--toml-handoff-v1", "review", str(self.root), "config/reviewed.toml"],
            env=self.fixture.environment,
            cwd=self.root,
            capture_output=True,
            check=True,
            timeout=30,
        )
        (self.root / "config/desktop-v2.scene").write_bytes(receipt.stdout)
        invoked = self.fixture.base / "python-bootstrap-called"
        for wrapper in ("run-configurator", "run-totalmarker"):
            (self.root / "scripts" / wrapper).write_text(
                "#!/bin/sh\n" + f'touch "{invoked}"\nexit 99\n'
            )
        # Fixture launchctl owns simulated lifecycle state: no real desktop job.
        for command in ("preview", "render", "start", "restart"):
            result = self.invoke_with_args(command, TOTALMARKER_PYTHON="/no-python-runtime")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertFalse(invoked.exists())
        job = self.fixture.desktop_bin / "launchctl.alt.json"
        plist = self.fixture.base / "Library/LaunchAgents/local.xplanet.desktop.alt.plist"
        saved = job.read_bytes(), plist.read_bytes(), plist.stat().st_ino
        old_output = (self.root / "output/preview/earth-render.png").read_bytes()
        replacement = self.package.with_suffix(".replacement")
        shutil.copy2(self.package, replacement)
        replacement.replace(self.package)
        for command in ("preview", "render", "start", "restart"):
            refused = self.invoke_with_args(command, TOTALMARKER_PYTHON="/no-python-runtime")
            self.assertEqual(refused.returncode, 2, refused.stdout + refused.stderr)
            self.assertIn("Stale TOML Configurator review", refused.stderr)
        self.assertEqual((job.read_bytes(), plist.read_bytes(), plist.stat().st_ino), saved)
        self.assertEqual((self.root / "output/preview/earth-render.png").read_bytes(), old_output)
        self.assertFalse(invoked.exists())

    def test_old_v2_refuses_before_preview_or_desktop_changes(self):
        self.prepare_v2()
        (self.root / "config/xplanet.toml").write_text("fixture")
        for command in ("preview", "render", "start", "restart"):
            with self.subTest(command=command):
                result = self.invoke_with_args(command, MOCK_V2_VERSION="Xplanet 2.2.3 (Rust renderer; TOML runtime)")
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("2.2.4 or later is required", result.stderr)
                self.assertIn("matching complete Xplanet archive", result.stderr)
        self.assertEqual(self.records(), [])
        self.assertFalse((self.root / "output/preview").exists())
        self.assertFalse((self.root / ".state/xplanet/renderer.path").exists())
        self.assertNotIn("--frame-pipe", [a[0] for a in self.v2_argv()])

    def test_v2_rejects_an_unknown_policy_version_before_rendering(self):
        self.prepare_v2()
        (self.root / "config/xplanet.toml").write_text("fixture")
        result = self.invoke_with_args("preview", MOCK_V2_HEADER="policy\t2")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("incompatible launcher policy format", result.stderr)
        self.assertEqual(
            self.v2_argv(),
            [["--launcher-policy-v1", str(self.root)]],
        )

    def test_v2_renderer_binding_refuses_a_symlink_without_executing_it(self):
        self.prepare_v2()
        (self.root / "config/xplanet.toml").write_text("fixture")
        outside = self.fixture.base / "outside"
        outside.write_text(str(self.package) + "\n")
        binding = self.root / ".state/xplanet/renderer.path"
        binding.parent.mkdir(parents=True)
        binding.symlink_to(outside)
        result = self.invoke_with_args("preview")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("unsafe", result.stderr)
        self.assertEqual(self.v2_argv(), [])
