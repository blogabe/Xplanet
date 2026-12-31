"""Public xp command contract at the existing shell entry, with offline providers.

Actual renderer, file publication, package/update, desktop and interactive
behavior remain covered by their respective suites. The stand-ins here
freeze the command boundary, not the implementation behind it.
"""
import re
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

from .support import PROJECT, Sandbox, copy_launcher
from .support_terminal import run_with_terminal_stdout


GROUPS = {
    "Explore and configure": ("config", "preview", "render", "santa"),
    "Install and maintain": ("bootstrap", "install", "setup", "update"),
    "Control the desktop": ("start", "stop", "restart", "earth", "desktop-wayland"),
    "Refresh data (Python TotalMarker)": (
        "clouds", "quake", "storm", "volcano", "norad", "eclipse", "aurora", "label",
    ),
    "Inspect and troubleshoot": ("log-view", "health", "diagnostics"),
    "Housekeeping and development": ("cleanup", "log-trim", "test"),
}

JSON_OUTPUT = '{"outcome":"failed"}\n'
DIAGNOSTIC = "provider diagnostic\n"


@unittest.skipUnless(Path("/bin/zsh").is_file(), "zsh command boundary")
class LauncherWiringTests(Sandbox):
    def setUp(self):
        super().setUp()
        scripts = self.root / "scripts"
        scripts.mkdir()
        self.launcher = scripts / "xplanet.sh"
        copy_launcher(self.launcher)
        shutil.copy2(PROJECT / "scripts/run-configurator", scripts / "run-configurator")
        guide = self.root / "docs/configurator/user-guide.md"
        guide.parent.mkdir(parents=True)
        shutil.copy2(PROJECT / "docs/configurator/user-guide.md", guide)
        config = self.root / "config"
        config.mkdir()
        (config / "xplanet.toml").write_text("schema_version = 1\n")

        self.tools = self.base / "commands"
        self.tools.mkdir()
        # The only Python chosen by the Wayland help/probe fixture.
        (self.tools / "python3").symlink_to(sys.executable)
        self.trace = self.base / "runner-arguments"
        self.setup_trace = self.base / "setup-arguments"
        self.python_trace = self.base / "python-arguments"
        self.python = self.base / "selected Python"
        self.python.write_text(
            '#!/bin/sh\n'
            'printf "%s\\n" "$@" > "$TM_PYTHON_TRACE"\n'
            'printf "%s\\n" "$TM_TEST_OUTPUT"\n'
            'printf "%s\\n" "$TM_TEST_STDERR" >&2\n'
            'exit "$TM_TEST_EXIT"\n')
        self.python.chmod(0o700)
        runner = scripts / "run-totalmarker"
        runner.write_text(
            '#!/bin/sh\n'
            'printf "%s\\n" "$@" > "$TM_TEST_TRACE"\n'
            'if [ "$1" = --python-path ]; then printf "%s\\n" "$TM_TEST_PYTHON"; exit 0; fi\n'
            'if [ -n "$TM_TEST_OUTPUT" ]; then printf "%s\\n" "$TM_TEST_OUTPUT"; fi\n'
            'if [ -n "$TM_TEST_STDERR" ]; then printf "%s\\n" "$TM_TEST_STDERR" >&2; fi\n'
            'exit "$TM_TEST_EXIT"\n')
        runner.chmod(0o700)
        setup = scripts / "xp-setup.sh"
        setup.write_text(
            '#!/bin/sh\n'
            ': > "$TM_SETUP_TRACE"\n'
            'for arg do printf "%s\\n" "$arg" >> "$TM_SETUP_TRACE"; done\n'
            'exit "$TM_TEST_EXIT"\n')
        setup.chmod(0o700)
        # No inherited configuration, interpreter selection, desktop session,
        # developer tools, provider credentials or real user home.
        self.environment = {
            "HOME": str(self.base), "ZDOTDIR": str(self.base),
            "TMPDIR": str(self.base), "PATH": f"{self.tools}:/usr/bin:/bin",
            "LC_ALL": "C", "TZ": "UTC", "PYTHONDONTWRITEBYTECODE": "1",
            "TM_TEST_TRACE": str(self.trace), "TM_SETUP_TRACE": str(self.setup_trace),
            "TM_PYTHON_TRACE": str(self.python_trace), "TM_TEST_PYTHON": str(self.python),
            "TM_TEST_EXIT": "37", "TM_TEST_OUTPUT": JSON_OUTPUT.rstrip("\n"),
            "TM_TEST_STDERR": DIAGNOSTIC.rstrip("\n"),
        }

    def invoke(self, *args, **environment):
        return subprocess.run(
            [str(self.launcher), *map(str, args)], cwd=self.base,
            env={**self.environment, **environment}, input="", text=True,
            capture_output=True, timeout=5,
        )

    def assert_delegated(self, args, expected, *, status=37):
        self.trace.unlink(missing_ok=True)
        result = self.invoke(*args, TM_TEST_EXIT=str(status))
        self.assertEqual(result.returncode, status, result.stderr)
        self.assertEqual(result.stdout, JSON_OUTPUT)
        self.assertEqual(result.stderr, DIAGNOSTIC)
        self.assertEqual(self.trace.read_text().splitlines(), list(expected))

    def assert_python_route(self, args, expected, *, status=37):
        self.python_trace.unlink(missing_ok=True)
        self.trace.unlink(missing_ok=True)
        result = self.invoke(*args, TM_TEST_EXIT=str(status))
        self.assertEqual(result.returncode, status, result.stderr)
        self.assertEqual(result.stdout, JSON_OUTPUT)
        self.assertEqual(result.stderr, DIAGNOSTIC)
        self.assertEqual(self.trace.read_text(), "--python-path\n")
        self.assertEqual(self.python_trace.read_text().splitlines(), list(map(str, expected)))

    def assert_no_products_or_state(self):
        for path in (self.trace, self.setup_trace, self.python_trace,
                     self.root / ".state", self.root / "output"):
            self.assertFalse(path.exists(), f"unexpected side effect: {path.name}")

    def test_products_delegate_json_and_errors_without_scheduled_banners(self):
        cases = [
            (("clouds",), ("clouds",)), (("quake",), ("quake",)),
            (("storm",), ("storm",)), (("volcano",), ("volcano",)),
            (("norad",), ("norad",)), (("eclipse",), ("eclipse",)),
            (("label",), ("labels",)), (("labels",), ("labels",)),
            (("aurora",), ("aurora",)),
            (("aurora", "--overlay-only"), ("aurora", "--overlay-only")),
            (("aurora", "--prepare"), ("aurora", "--prepare")),
        ]
        before = sorted(p.relative_to(self.root) for p in self.root.rglob("*"))
        for args, expected in cases:
            with self.subTest(args=args):
                self.assert_delegated(args, expected)
                self.assertEqual(sorted(p.relative_to(self.root) for p in self.root.rglob("*")), before)

    def test_interactive_product_has_banner_and_preserves_json(self):
        environment = {**self.environment, "TM_TEST_EXIT": "0",
                       "TM_TEST_OUTPUT": '{"outcome":"unchanged"}', "TM_TEST_STDERR": ""}
        result, output = run_with_terminal_stdout(
            [str(self.launcher), "quake"], cwd=self.base, env=environment)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Fetching live USGS earthquake data", output)
        self.assertIn('{"outcome":"unchanged"}', output)
        self.assertEqual(self.trace.read_text(), "quake\n")

    def test_setup_forwards_arguments_and_exit_status(self):
        for options in ((), ("--dry-run",), ("--check",), ("--defaults",), ("--help",)):
            with self.subTest(options=options):
                self.setup_trace.unlink(missing_ok=True)
                result = self.invoke("setup", *options)
                self.assertEqual(result.returncode, 37, result.stderr)
                self.assertEqual(self.setup_trace.read_text().splitlines(), list(options))
                self.assertEqual((result.stdout, result.stderr), ("", ""))
        self.assertFalse((self.root / ".state").exists())

    def test_log_trim_forwards_options_and_status_without_loading_mac_helpers(self):
        self.assert_delegated(("log-trim", "--dry-run", "--days", "12"),
                              ("log-trim", "--dry-run", "--days", "12"))
        self.assertFalse((self.root / ".state").exists())

    def test_log_view_forwards_options_without_loading_mac_helpers(self):
        args = ("log-view", "--file", "logs/custom path.log")
        self.assert_delegated(args, args, status=1)
        self.assertFalse((self.root / ".state").exists())

    def test_health_options_and_internal_menu_dashboard_keep_their_contract(self):
        for options in ((), ("--live", "--json"), ("--verbose",),
                        ("--live", "--verbose"), ("--dashboard",)):
            with self.subTest(options=options):
                args = ("health", *options)
                self.assert_delegated(args, args, status=1)
        help_result = self.invoke("health", "--help", TM_TEST_EXIT="0", TM_TEST_STDERR="")
        self.assertEqual(help_result.returncode, 0)
        self.assertEqual(self.trace.read_text().splitlines(), ["health", "--help"])
        self.assertEqual(help_result.stdout, JSON_OUTPUT +
            "macOS only: xplanet.sh health --desktop reports the managed desktop frame status.\n"
            "macOS only: xplanet.sh health --wallpaper reports gallery and cache storage.\n")
        self.assertEqual(help_result.stderr, "")

    def test_other_commands_still_reject_extra_arguments(self):
        for command in ("clouds", "quake", "storm", "volcano", "norad", "eclipse",
                        "label", "labels", "test", "start", "stop", "earth",
                        "--v2-renderer-path", "--v2-configurator-context", "--help"):
            with self.subTest(command=command):
                result = self.invoke(command, "--check")
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertEqual(result.stderr, "xplanet.sh: expected exactly one command; use --help\n")
        self.assert_no_products_or_state()

    def test_invalid_options_refuse_before_workflow_side_effects(self):
        cases = {
            ("preview", "--at", "not-a-clock"): "xplanet.sh: expected --at YYYY-MM-DDTHH:MM:SSZ",
            ("render", "--at"): "xplanet.sh: expected --at YYYY-MM-DDTHH:MM:SSZ",
            ("bootstrap", "--legacy-1.6"): "xplanet.sh: bootstrap accepts only --defaults",
            ("bootstrap", "--help"): "xplanet.sh: bootstrap accepts only --defaults",
            ("install", "--legacy-1.6"): "xplanet.sh: Unexpected install option; use install --help.",
            ("install", "--with-cspice"): "xplanet.sh: Unexpected install option; use install --help.",
            ("install", "--defaults", "--keep-options"): "xplanet.sh: Unexpected install option; use install --help.",
            ("update", "--homebrew-v2-cspice"): "xplanet.sh: Unexpected update option; use update --help.",
            ("update", "--defaults"): "xplanet.sh: Unexpected update option; use update --help.",
            ("restart", "--bad"): "xplanet.sh: restart accepts only --cleanup",
            ("restart", "--cleanup"): "xplanet.sh: wallpaper cleanup requires Terminal; use cleanup --dry-run for a report",
            ("cleanup", "--dry-run", "--help"): "xplanet.sh: cleanup accepts only --dry-run or --help",
            ("health", "--desktop", "--json"): "xplanet.sh: health --desktop must be used on its own",
            ("health", "--wallpaper", "--verbose"): "xplanet.sh: health --wallpaper must be used on its own",
            ("diagnostics", "--renderer", "relative"): "xplanet.sh: diagnostic renderer must be an absolute executable path",
            ("diagnostics", "--show", "--save"): "xplanet.sh: --show and --save are mutually exclusive",
            ("diagnostics", "--help", "extra"): "xplanet.sh: diagnostics --help takes no other arguments",
            ("config", "--prepare", "extra"): "--prepare takes no other options",
            ("config", "--guide", "extra"): "--guide takes no other options",
        }
        before = sorted(p.relative_to(self.root) for p in self.root.rglob("*"))
        for args, message in cases.items():
            with self.subTest(args=args):
                result = self.invoke(*args)
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (2, "", message + "\n"))
        unknown = self.invoke("not-a-command")
        self.assertEqual((unknown.returncode, unknown.stdout), (2, ""))
        self.assertTrue(unknown.stderr.startswith("Usage: scripts/xplanet.sh"))
        self.assertTrue(unknown.stderr.endswith("xplanet.sh: unknown command: not-a-command\n"))
        self.assert_no_products_or_state()
        self.assertEqual(sorted(p.relative_to(self.root) for p in self.root.rglob("*")), before)

    def test_regression_suite_delegates_to_totalmarker_launcher(self):
        self.assert_delegated(("test",), ("--test",))

    def test_santa_delegates_only_to_the_offline_replay(self):
        options = ("--output-dir", str(self.base / "new replay"), "--watch",
                   "--renderer", str(self.base / "local renderer"))
        for args in (("--help",), options):
            with self.subTest(args=args):
                self.assert_delegated(("santa", *args), ("--santa-replay", *args))

    def test_configurator_options_route_to_existing_modules_without_install_or_apply(self):
        root = str(self.root)
        scene, candidate = "saved scene.toml", "candidate scene.toml"
        renderer = str(self.base / "selected renderer")
        prefix = ("-P", "-s", "-B", "-m")
        cases = [
            (("--prepare",), ("configurator.runtime", "--prepare", root)),
            (("--review-scene", scene, "--candidate", candidate, "--renderer", renderer),
             ("configurator.proposal_review", "--review-scene", scene, "--candidate", candidate, "--renderer", renderer)),
            (("--preview-pack", "scene pack.zip", "--renderer", renderer, "--destination", "new preview.png"),
             ("configurator.scene_pack", "--preview-pack", "scene pack.zip", "--renderer", renderer, "--destination", "new preview.png")),
            (("--review-toml-handoff", scene, "--receipt", "new receipt.json", "--fixed-files"),
             ("configurator.toml_handoff", "--root", root, "--review-toml-handoff", scene, "--receipt", "new receipt.json", "--fixed-files")),
            (("--select-toml-handoff", "new receipt.json", "--expect-selected", "custom"),
             ("configurator.toml_handoff", "--root", root, "--select-toml-handoff", "new receipt.json", "--expect-selected", "custom")),
            (("--use-custom-toml", "--expect-selected", "review-id"),
             ("configurator.toml_handoff", "--root", root, "--use-custom-toml", "--expect-selected", "review-id")),
            (("--show-toml-selection",),
             ("configurator.toml_handoff", "--root", root, "--show-toml-selection")),
        ]
        for options, expected in cases:
            with self.subTest(options=options):
                self.assert_python_route(("config", *options), (*prefix, *expected))
        # Configuration status is passed through, including cancellation,
        # unavailable/uncertain and signal-derived outcomes.
        for status in (0, 3, 4, 5, 129, 130, 143):
            with self.subTest(status=status):
                self.assert_python_route(("config", "--show-toml-selection"),
                    (*prefix, "configurator.toml_handoff", "--root", root, "--show-toml-selection"),
                    status=status)
        self.trace.unlink()
        self.python_trace.unlink()
        for options in ((), ("--renderer", renderer), ("--scene", scene, "--project-root", root)):
            result = self.invoke("config", *options)
            self.assertEqual((result.returncode, result.stdout, result.stderr),
                (2, "", "Configurator requires an interactive terminal; use config --help.\n"))
        guide = self.invoke("config", "--guide")
        self.assertEqual((guide.returncode, guide.stderr), (0, ""))
        self.assertEqual(guide.stdout, (self.root / "docs/configurator/user-guide.md").read_text())
        self.assert_no_products_or_state()

    def test_diagnostics_and_wallpaper_reports_route_to_existing_helpers(self):
        prefix = ("-P", "-s", "-B", "-m", "configurator.binary_diagnostics",
                  "--root", self.root, "--selection")
        diagnostic = self.base / "renderer path"
        self.assert_python_route(("diagnostics", "--renderer", diagnostic, "--verbose", "--save"),
            (*prefix, "explicit", "--renderer", diagnostic, "--verbose", "--save"))
        self.assert_python_route(("diagnostics", "--show", "--verbose"),
            (*prefix, "path", "--show", "--verbose"))
        cleanup = self.root / "scripts/lib/xplanet/wallpaper-cleanup.py"
        self.assert_python_route(("cleanup", "--dry-run"), ("-I", "-B", cleanup, "preview"))
        self.assert_python_route(("health", "--wallpaper"), ("-I", "-B", cleanup, "health"))
        self.assertFalse((self.root / ".state").exists())
        self.assertFalse((self.root / "output").exists())

    def test_archive_install_and_update_refuse_without_homebrew_or_git(self):
        # A controlled PATH cannot reach a real Homebrew installation. The
        # only git command is a failing read-only discovery stand-in.
        (self.tools / "dirname").symlink_to(shutil.which("dirname", path="/usr/bin:/bin"))
        git = self.tools / "git"
        git.write_text("#!/bin/sh\nexit 128\n")
        git.chmod(0o700)
        for args, message in (
            (("install", "--defaults"), "Homebrew is required for install"),
            (("install", "--homebrew-v2", "--keep-options"), "Homebrew is required for install"),
            (("update",), "use update --homebrew-v2 with the matching Homebrew installation"),
            (("update", "--homebrew-v2", "--keep-options"), "update requires a Git checkout"),
        ):
            with self.subTest(args=args):
                result = self.invoke(*args, PATH=str(self.tools))
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (2, "", f"xplanet.sh: {message}\n"))
        self.assert_no_products_or_state()

    def test_wayland_and_mac_desktop_boundaries_are_platform_specific(self):
        if sys.platform == "darwin":
            result = self.invoke("desktop-wayland", "--help")
            self.assertEqual((result.returncode, result.stdout, result.stderr),
                (2, "", "xplanet.sh: desktop-wayland requires Linux with a supported Wayland desktop\n"))
        else:
            self.assertEqual(sys.platform, "linux")
            shutil.copytree(PROJECT / "presenters/linux", self.root / "presenters/linux")
            for args, options in (
                (("--help",), ("probe", "run", "restore")),
                (("run", "--help"), ("--cache", "--renderer", "--scene", "--project-root", "--interval", "--restore-fit")),
                (("restore", "--help"), ("--cache", "--restore-fit")),
            ):
                with self.subTest(args=args):
                    result = self.invoke("desktop-wayland", *args)
                    self.assertEqual((result.returncode, result.stderr), (0, ""))
                    for option in options:
                        self.assertIn(option, result.stdout)
            no_session = self.invoke("desktop-wayland", "probe")
            self.assertEqual((no_session.returncode, no_session.stdout), (1, ""))
            self.assertIn("requires a local non-root Wayland session", no_session.stderr)
            missing_args = self.invoke("desktop-wayland", "run")
            self.assertEqual((missing_args.returncode, missing_args.stdout), (2, ""))
            self.assertIn("required", missing_args.stderr)

            # Current macOS-only entrypoints on Linux do not offer a
            # lifecycle. Fail before any desktop process operation.
            getconf = self.tools / "getconf"
            getconf.write_text("#!/bin/sh\nexit 1\n")
            getconf.chmod(0o700)
            for command in ("start", "stop", "restart"):
                result = self.invoke(command)
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                    (2, "", "xplanet.sh: cannot locate this user's local runtime directory\n"))
            # The real cleanup helper refuses Linux before inspecting a home.
            for args in (("cleanup", "--dry-run"), ("health", "--wallpaper")):
                result = self.invoke(*args, TM_TEST_PYTHON=sys.executable)
                self.assertEqual((result.returncode, result.stdout), (2, ""))
                self.assertIn("cleanup is for the logged-in macOS user; do not use sudo", result.stderr)
            self.trace.unlink()
        self.assert_no_products_or_state()

    def test_help_names_install_setup_and_lifecycle_commands(self):
        result = self.invoke("--help")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        headings = list(GROUPS)
        rows = re.findall(r"^  ([a-z][a-z-]*) {2,}", result.stdout, re.M)
        self.assertEqual(rows, [command for commands in GROUPS.values() for command in commands])
        self.assertEqual(sorted(headings, key=result.stdout.index), headings)
        for index, (heading, commands) in enumerate(GROUPS.items()):
            end = result.stdout.index(headings[index + 1]) if index + 1 < len(headings) else result.stdout.index("Detailed help:")
            section = result.stdout[result.stdout.index(heading):end]
            for command in commands:
                self.assertEqual(rows.count(command), 1)
                self.assertIn("  " + command + " ", section)
        self.assertLessEqual(max(map(len, result.stdout.splitlines())), 78)
        self.assertIn("Remove desktop job; stop this user's xplanet2 processes", result.stdout)
        self.assertIn("alias: labels", result.stdout)
        self.assertIn("Render the current scene", result.stdout)
        for alias in ((), ("help",), ("-h",)):
            aliased = self.invoke(*alias)
            self.assertEqual((aliased.returncode, aliased.stdout, aliased.stderr),
                             (0, result.stdout, ""))
        for args, options in (
            (("install", "--help"), ("--homebrew-v2", "--defaults", "--keep-options")),
            (("update", "--help"), ("--homebrew-v2", "--keep-options")),
            (("config", "--help"), ("--prepare", "--renderer", "--scene", "--project-root",
                "--review-scene", "--candidate", "--preview-pack", "--destination",
                "--review-toml-handoff", "--receipt", "--fixed-files",
                "--select-toml-handoff", "--expect-selected", "--show-toml-selection", "--use-custom-toml")),
            (("diagnostics", "--help"), ("--renderer", "--verbose", "--save", "--show")),
            (("cleanup", "--help"), ("--dry-run", "--help", "restart --cleanup")),
        ):
            with self.subTest(args=args):
                help_result = self.invoke(*args)
                self.assertEqual((help_result.returncode, help_result.stderr), (0, ""))
                for option in options:
                    self.assertIn(option, help_result.stdout)
                for retired in ("--legacy-1.6", "--homebrew-v2-cspice", "--use-legacy", "--select-revision"):
                    self.assertNotIn(retired, help_result.stdout)
        self.assert_no_products_or_state()
