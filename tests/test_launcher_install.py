"""The install workflow is exercised only with isolated command stubs."""
import os
import shutil
import subprocess
import sys

from .support import copy_launcher, PROJECT, Sandbox, SWITCH_GUIDE


class LauncherInstallTests(Sandbox):
    def setUp(self):
        super().setUp()
        scripts = self.root / "scripts"
        scripts.mkdir()
        self.launcher = scripts / "xplanet.sh"
        copy_launcher(self.launcher)
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.trace = self.base / "trace"
        self.config = self.root / "config"
        self.config.mkdir()
        self.environment = {
            **os.environ,
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "TM_TRACE": str(self.trace),
            "TM_FAIL": "",
            "TM_SETUP_EXIT": "0",
        }
        self.prepare_package()

    def prepare_package(self):
        (self.config / "launcher.toml").write_text("# v2\n")
        self.prefix = self.base / "opt/xplanet2"
        (self.prefix / "libexec/bin").mkdir(parents=True)
        (self.prefix / "bin").mkdir()
        fonts = self.prefix / "libexec/share/xplanet/fonts"
        fonts.mkdir(parents=True)
        (fonts / "FreeMonoBold.ttf").write_bytes(b"mock font")
        self._script(self.prefix / "libexec/bin/xplanet2", '''#!/bin/sh
if [ "$1" = --validate ] && [ "$2" = --scene ] && [ "$4" = --project-root ]; then
    grep -q '^accent_size_offset = 4$' "$3" &&
        grep -q '^markers = .*"markers/accent".*"markers/absent"' "$3" &&
        grep -q 'fontrole=accent$' "$5/markers/accent" || exit 89
    printf 'scene parser checked\n' >> "$TM_TRACE"
    case "${TM_OLD_V2:-}" in
        offset) printf '%s\n' '{"valid":false,"diagnostics":[{"code":"invalid_toml"}]}'; exit 2 ;;
        marker) printf '%s\n' '{"valid":false,"diagnostics":[{"code":"invalid_marker"}]}'; exit 0 ;;
    esac
    printf '%s\n' '{"valid":true,"diagnostics":[]}'
fi
''')
        self._script(self.prefix / "libexec/bin/xplanet-desktop", "#!/bin/sh\nexit 0\n")
        (self.prefix / "bin/xplanet2").symlink_to("../libexec/bin/xplanet2")
        self.environment["TM_PREFIX"] = str(self.prefix)
        self._script(self.launcher.with_name("xp-setup.sh"), """#!/bin/sh
printf 'bound %s\n' "$XPLANET_V2_MANAGED_BIN" >> "$TM_TRACE"
printf 'setup %s\n' "$*" >> "$TM_TRACE"
exit "$TM_SETUP_EXIT"
""")
        formula = self.prefix / "xplanet2.rb"
        formula.write_text("class Xplanet2 < Formula; end\n")
        self._script(self.bin / "brew", '''#!/bin/sh
printf 'brew %s\n' "$*" >> "$TM_TRACE"
if [ -n "$TM_FAIL" ] && [ "$TM_FAIL" = "$*" ]; then exit 17; fi
case "$*" in
  'tap blogabe/xplanet'|'trust --formula blogabe/xplanet/xplanet2'|'install python') ;;
  '--prefix --installed blogabe/xplanet/xplanet2')
    if [ ! -f "$TM_PREFIX/INSTALL_RECEIPT.json" ]; then
      if [ "${TM_FAILED_PREFIX_OUTPUT:-}" = 1 ]; then printf '%s\n' "$TM_PREFIX"; fi
      exit 1
    fi
    printf '%s\n' "$TM_PREFIX" ;;
  '--repository blogabe/xplanet') printf '%s\n' "$TM_PREFIX" ;;
  'info --json=v2 --formula blogabe/xplanet/xplanet2')
    [ "${TM_CHANGE_RECIPE:-}" != 1 ] || echo '# changed' >> "$TM_PREFIX/xplanet2.rb"
    echo '{"formulae":[{"full_name":"blogabe/xplanet/xplanet2","options":[]}]}' ;;
  'install --formula --build-from-source blogabe/xplanet/xplanet2')
    mkdir "$TM_PREFIX/.brew"
    cp "$TM_PREFIX/xplanet2.rb" "$TM_PREFIX/.brew/xplanet2.rb"
    [ "${TM_CHANGE_INSTALLED_RECIPE:-}" != 1 ] || echo '# changed' >> "$TM_PREFIX/.brew/xplanet2.rb"
    printf '{"source":{"tap":"blogabe/xplanet","path":"%s/xplanet2.rb"},"used_options":[]}\n' "$TM_PREFIX" > "$TM_PREFIX/INSTALL_RECEIPT.json" ;;
  *) exit 19 ;;
esac
''')

    def run_install(self, *arguments, **environment):
        return subprocess.run(
            [str(self.launcher), "install", *(arguments or ("--defaults",))],
            cwd=self.base, env={**self.environment, **environment}, input="",
            capture_output=True, text=True, timeout=5,
        )

    def test_install_builds_the_formula_and_hands_its_keg_to_setup(self):
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = self.trace.read_text().splitlines()
        self.assertIn("brew trust --formula blogabe/xplanet/xplanet2", calls)
        self.assertIn(f"bound {self.prefix}/bin/xplanet2", calls)
        self.assertIn("setup --defaults", calls)
        self.assertIn("brew --repository blogabe/xplanet", calls)
        self.assertFalse(any(call.startswith("brew formula ") for call in calls))

    def test_empty_formula_directory_does_not_hide_root_recipe(self):
        (self.prefix / "Formula").mkdir()
        (self.prefix / "HomebrewFormula").mkdir()
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_invalid_higher_priority_recipe_never_falls_through(self):
        first = self.prefix / "Formula"
        first.mkdir()
        (first / "xplanet2.rb").symlink_to(self.prefix / "xplanet2.rb")
        result = self.run_install()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("Could not locate the formula being reviewed", result.stderr)
        self.assertNotIn("brew install --formula", self.trace.read_text())

    def test_fresh_install_defaults_to_the_stock_scene(self):
        (self.config / "launcher.toml").unlink()
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('scene = "stock"', (self.config / "launcher.toml").read_text())
        self.assertIn("brew trust --formula blogabe/xplanet/xplanet2", self.trace.read_text())

    def test_existing_binding_blocks_a_different_renderer_before_brew_changes(self):
        self.assertEqual(self.run_install().returncode, 0)
        other = self.base / "other/bin/xplanet2"
        other.parent.mkdir(parents=True)
        self._script(other, "#!/bin/sh\nexit 0\n")
        binding = self.config.parent / ".state/xplanet/renderer.path"
        binding.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        binding.write_text(str(other) + "\n")
        binding.chmod(0o600)
        self.trace.unlink()

        blocked = self.run_install()
        self.assertEqual(blocked.returncode, 1, blocked.stdout + blocked.stderr)
        self.assertIn("selected formula differs from the saved renderer", blocked.stderr)
        self.assertEqual(binding.read_text(), str(other) + "\n")
        calls = self.trace.read_text().splitlines()
        self.assertEqual(calls, ["brew --prefix --installed blogabe/xplanet/xplanet2"])

        binding.write_text(str(self.prefix / "bin/xplanet2") + "\n")
        before = binding.read_bytes()
        same = self.run_install()
        self.assertEqual(same.returncode, 0, same.stdout + same.stderr)
        self.assertEqual(binding.read_bytes(), before)

    def test_retired_cspice_renderer_gets_the_pinned_switch_guide(self):
        self.assertEqual(self.run_install().returncode, 0)
        keg = self.base / "opt/xplanet2-cspice"
        shutil.copytree(self.prefix, keg, symlinks=True)
        binding = self.config.parent / ".state/xplanet/renderer.path"
        binding.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        binding.write_text(str(keg / "bin/xplanet2") + "\n")
        binding.chmod(0o600)
        old_keg = {path: path.read_bytes() for path in keg.rglob("*") if path.is_file()}
        old_config = {path: path.read_bytes() for path in self.config.rglob("*") if path.is_file()}
        self.trace.unlink()
        blocked = self.run_install()
        self.assertEqual(blocked.returncode, 1, blocked.stdout + blocked.stderr)
        self.assertIn("Nothing was changed", blocked.stderr)
        self.assertIn(SWITCH_GUIDE, blocked.stderr)
        self.assertNotIn("Use update", blocked.stderr)
        self.assertEqual(binding.read_text(), str(keg / "bin/xplanet2") + "\n")
        self.assertEqual({path: path.read_bytes() for path in keg.rglob("*") if path.is_file()},
                         old_keg)
        self.assertEqual({path: path.read_bytes() for path in self.config.rglob("*")
                          if path.is_file()}, old_config)
        self.assertEqual(self.trace.read_text().splitlines(),
                         ["brew --prefix --installed blogabe/xplanet/xplanet2"])

    def test_fresh_checkout_installs_despite_output_from_failed_prefix_lookup(self):
        (self.config / "launcher.toml").unlink()
        self.environment["TM_FAILED_PREFIX_OUTPUT"] = "1"
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("Keeping the installed renderer", result.stdout)
        calls = self.trace.read_text().splitlines()
        self.assertIn("brew install --formula --build-from-source blogabe/xplanet/xplanet2",
                      calls)
        self.assertIn("scene parser checked", calls)
        self.assertIn("setup --defaults", calls)
        self.assertIn('scene = "stock"', (self.config / "launcher.toml").read_text())

    def test_existing_incompatible_renderer_refuses_before_python_or_setup(self):
        self.assertEqual(self.run_install().returncode, 0)
        self.trace.unlink()
        (self.config / "launcher.toml").unlink()
        self.environment["TM_OLD_V2"] = "offset"
        result = self.run_install()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("xplanet2 2.2.4 or later", result.stderr)
        self.assertIn("brew upgrade blogabe/xplanet/xplanet2", result.stderr)
        self.assertIn("Keeping the installed renderer", result.stdout)
        calls = self.trace.read_text().splitlines()
        self.assertIn("scene parser checked", calls)
        self.assertNotIn("brew install python", calls)
        self.assertFalse(any(call.startswith(("setup ", "brew upgrade ", "brew reinstall "))
                             for call in calls))
        self.assertFalse((self.config / "launcher.toml").exists())

    def test_marker_validation_refuses_even_with_successful_exit(self):
        self.assertEqual(self.run_install().returncode, 0)
        self.trace.unlink()
        self.environment["TM_OLD_V2"] = "marker"
        result = self.run_install()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("cannot validate the accent-label scene", result.stderr)
        self.assertIn("brew upgrade blogabe/xplanet/xplanet2", result.stderr)
        calls = self.trace.read_text().splitlines()
        self.assertIn("scene parser checked", calls)
        self.assertNotIn("brew install python", calls)
        self.assertFalse(any(call.startswith("setup ") for call in calls))

    def test_install_refuses_outside_binary_or_shared_presenter(self):
        for invalid in ("outside binary", "shared presenter"):
            with self.subTest(invalid=invalid):
                shutil.rmtree(self.base / "opt", ignore_errors=True)
                self.trace.unlink(missing_ok=True)
                self.prepare_package()
                if invalid == "outside binary":
                    public = self.prefix / "bin/xplanet2"
                    public.unlink()
                    outside = self.base / "outside/xplanet2"
                    outside.parent.mkdir(exist_ok=True)
                    self._script(outside, "#!/bin/sh\nexit 0\n")
                    public.symlink_to(outside)
                else:
                    self._script(self.prefix / "bin/xplanet-desktop", "#!/bin/sh\nexit 0\n")
                result = self.run_install()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("private renderer or presenter layout", result.stderr)
                self.assertNotIn("bound ", self.trace.read_text())

    @staticmethod
    def _script(path, content):
        path.write_text(content)
        path.chmod(0o755)

    def calls(self):
        return self.trace.read_text().splitlines() if self.trace.exists() else []

    def test_setup_exit_status_is_returned(self):
        result = self.run_install(TM_SETUP_EXIT="37")
        self.assertEqual(result.returncode, 37, result.stderr)
        self.assertEqual(self.calls()[-1], "setup --defaults")
        self.assertNotIn("desktop background", result.stdout)

    def test_failed_homebrew_step_stops_before_setup(self):
        for step, message in (
            ("trust --formula blogabe/xplanet/xplanet2", "Could not trust"),
            ("install python", "Could not install Homebrew Python"),
        ):
            with self.subTest(step=step):
                self.trace.unlink(missing_ok=True)
                result = self.run_install(TM_FAIL=step)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(message, result.stderr)
                self.assertEqual(self.calls()[-1], "brew " + step)

    def test_new_homebrew_python_survives_install_handoff_and_fresh_shell(self):
        scripts = self.root / "scripts"
        for name in ("xp-setup.sh", "run-totalmarker"):
            shutil.copy2(PROJECT / "scripts" / name, scripts / name)
        for name in ("xplanet.example.toml", "totalmarker.example.toml", "earth.example"):
            shutil.copy2(PROJECT / "config" / name, self.config / name)
        renderer = self.prefix / "libexec/bin/xplanet2"
        renderer.write_text(renderer.read_text() + '''
if [ "$1" = --launcher-policy-v1 ]; then
    printf 'policy\\t1\\nscene\\tconfig/xplanet.toml\\nlive\\ttrue\\ntransport\\tone-shot\\n'
fi
''')
        brew_prefix = self.base / "Homebrew prefix with spaces"
        (brew_prefix / "bin").mkdir(parents=True)
        selected = brew_prefix / "bin/python3"
        self._script(self.bin / "python3", "#!/bin/sh\nexit 1\n")
        brew = self.bin / "brew"
        brew.write_text(brew.read_text().replace("|'install python') ;;", ''') ;;
  'install python') ln -sf "$TM_PYTHON" "$TM_BREW_PREFIX/bin/python3" ;;
  --prefix) printf '%s\\n' "$TM_BREW_PREFIX" ;;'''))
        for name in ("dirname", "grep", "readlink", "ln", "cat", "mkdir", "chmod", "rm",
                     "mktemp", "cp", "mv", "shasum"):
            (self.bin / name).symlink_to(shutil.which(name))
        home = self.base / "home"
        home.mkdir()
        self.environment.update(PATH=str(self.bin), HOME=str(home),
                                TM_BREW_PREFIX=str(brew_prefix), TM_PYTHON=sys.executable)
        self.environment.pop("TOTALMARKER_PYTHON", None)
        installed = self.run_install()
        self.assertEqual(installed.returncode, 0, installed.stderr)
        self.assertTrue(selected.is_symlink())
        self.assertIn(f"TotalMarker will use {selected}", installed.stdout)
        self.assertIn("brew --prefix", self.calls())
        self.assertEqual((self.config.parent / ".state/xplanet/renderer.path").read_text(),
                         str(self.prefix / "bin/xplanet2") + "\n")
        standalone = subprocess.run([str(self.launcher), "setup"], cwd=self.base,
                                    env=self.environment, input="y\nq\n",
                                    text=True, capture_output=True, check=False)
        self.assertEqual(standalone.returncode, 3, standalone.stderr)
        self.assertIn(f"TotalMarker will use {selected}", standalone.stdout)
        bad_override = self.run_install(TOTALMARKER_PYTHON=str(self.base / "missing-python"))
        self.assertEqual(bad_override.returncode, 2)
        self.assertIn("TOTALMARKER_PYTHON is not an executable", bad_override.stderr)

    def test_install_rejects_setup_and_build_options(self):
        for option in ("--check", "--legacy-1.6", "--with-cspice"):
            with self.subTest(option=option):
                result = self.run_install(option)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(self.calls(), [])

    def test_formula_change_during_review_stops_before_build(self):
        result = self.run_install(TM_CHANGE_RECIPE="1")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("formula changed during review", result.stderr)
        self.assertFalse(any(call.startswith("brew install") for call in self.calls()))

    def test_installed_recipe_must_match_review_before_python_and_setup(self):
        result = self.run_install(TM_CHANGE_INSTALLED_RECIPE="1")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("differs from the reviewed recipe", result.stderr)
        self.assertNotIn("brew install python", self.calls())
        self.assertFalse(any(call.startswith("setup") for call in self.calls()))
