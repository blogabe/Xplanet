"""Fixture-only launchd and foreground tests for the local warm mode."""

import json
import plistlib
import subprocess
import sys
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
            "'definition_entry': os.environ.get('XPLANET_DESKTOP_TRANSPORT')}) + '\\n')\n"
            "if sys.argv[1:] == ['--capabilities']:\n"
            "    print(os.environ.get('MOCK_HELPER_CAPABILITIES', ''))\n"
            "    sys.exit(int(os.environ.get('MOCK_CAPABILITY_EXIT', '0')))\n"
        )
        self.helper.chmod(0o700)
        self.fixture.environment["MOCK_HELPER_LOG"] = str(self.log)
        self.fixture.environment["MOCK_HELPER_CAPABILITIES"] = "Warm frame transport: 1"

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
                    XPLANET_V2_WARM="raw", XPLANET_DESKTOP_TRANSPORT="warm-rgbx"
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
