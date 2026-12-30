"""The install workflow is exercised only with isolated command stubs."""
import os
import re
import shlex
import shutil
import subprocess
import sys

from .build_options_support import INSTALL_BREW_FIXTURE
from .support import copy_launcher, PROJECT, Sandbox, SWITCH_GUIDE, wait_for_prompt


LEGACY_FIXTURES = PROJECT / "tests/fixtures/legacy-setup"


class LauncherInstallTests(Sandbox):
    def prepare_managed_v2_install(self):
        (self.config / "launcher.toml").write_text("# v2\n")
        self.v2_prefix = self.base / "opt/xplanet2"
        (self.v2_prefix / "libexec/bin").mkdir(parents=True)
        (self.v2_prefix / "bin").mkdir()
        fonts = self.v2_prefix / "libexec/share/xplanet/fonts"
        fonts.mkdir(parents=True)
        (fonts / "FreeMonoBold.ttf").write_bytes(b"mock font")
        self._script(self.v2_prefix / "libexec/bin/xplanet2", '''#!/bin/sh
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
        self._script(self.v2_prefix / "libexec/bin/xplanet-desktop", "#!/bin/sh\nexit 0\n")
        (self.v2_prefix / "bin/xplanet2").symlink_to("../libexec/bin/xplanet2")
        self.environment["TM_PREFIX"] = str(self.v2_prefix)
        self._script(self.launcher.with_name("xp-setup.sh"), """#!/bin/sh
printf 'bound %s\n' "$XPLANET_V2_MANAGED_BIN" >> "$TM_TRACE"
printf 'setup %s\n' "$*" >> "$TM_TRACE"
""")
        formula = self.v2_prefix / "xplanet2.rb"
        formula.write_text("class Xplanet2 < Formula; end\n")
        self._script(self.bin / "brew", '''#!/bin/sh
printf 'brew %s\n' "$*" >> "$TM_TRACE"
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
    echo '{"formulae":[{"full_name":"blogabe/xplanet/xplanet2","options":[]}]}' ;;
  'install --formula --build-from-source blogabe/xplanet/xplanet2')
    mkdir "$TM_PREFIX/.brew"
    cp "$TM_PREFIX/xplanet2.rb" "$TM_PREFIX/.brew/xplanet2.rb"
    printf '{"source":{"tap":"blogabe/xplanet","path":"%s/xplanet2.rb"},"used_options":[]}\n' "$TM_PREFIX" > "$TM_PREFIX/INSTALL_RECEIPT.json" ;;
  *) exit 19 ;;
esac
''')

    def run_install_v2(self, flag="--homebrew-v2"):
        return subprocess.run(
            [str(self.launcher), "install", flag, "--defaults"],
            env=self.environment, capture_output=True, text=True, timeout=5,
        )

    def test_managed_v2_installs_and_hands_off_only_the_distinct_keg(self):
        self.prepare_managed_v2_install()
        stable = (self.prefix / "bin/xplanet").read_bytes()
        result = self.run_install_v2()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = self.trace.read_text().splitlines()
        self.assertIn("brew trust --formula blogabe/xplanet/xplanet2", calls)
        self.assertNotIn("brew trust --formula blogabe/xplanet/xplanet", calls)
        self.assertIn(f"bound {self.v2_prefix}/bin/xplanet2", calls)
        self.assertIn("setup --defaults", calls)
        self.assertIn("brew --repository blogabe/xplanet", calls)
        self.assertFalse(any(call.startswith("brew formula ") for call in calls))
        self.assertEqual((self.prefix / "bin/xplanet").read_bytes(), stable)

    def test_empty_formula_directory_does_not_hide_root_recipe(self):
        self.prepare_managed_v2_install()
        (self.v2_prefix / "Formula").mkdir()
        (self.v2_prefix / "HomebrewFormula").mkdir()
        result = self.run_install_v2()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_invalid_higher_priority_recipe_never_falls_through(self):
        self.prepare_managed_v2_install()
        first = self.v2_prefix / "Formula"
        first.mkdir()
        (first / "xplanet2.rb").symlink_to(self.v2_prefix / "xplanet2.rb")
        result = self.run_install_v2()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("Could not locate the formula being reviewed", result.stderr)
        self.assertNotIn("brew install --formula", self.trace.read_text())

    def test_fresh_install_defaults_to_stock_xp2_without_writing_legacy_files(self):
        self.prepare_managed_v2_install()
        (self.config / "launcher.toml").unlink()
        for name in ("xp.def", "xp.conf"):
            (self.config / name).unlink(missing_ok=True)
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('scene = "stock"', (self.config / "launcher.toml").read_text())
        self.assertFalse((self.config / "xp.def").exists())
        self.assertFalse((self.config / "xp.conf").exists())
        self.assertIn("brew trust --formula blogabe/xplanet/xplanet2", self.trace.read_text())

    def test_existing_v2_binding_blocks_a_different_renderer_before_brew_changes(self):
        self.prepare_managed_v2_install()
        self.assertEqual(self.run_install_v2().returncode, 0)
        other = self.base / "other/bin/xplanet2"
        other.parent.mkdir(parents=True)
        self._script(other, "#!/bin/sh\nexit 0\n")
        binding = self.config.parent / ".state/xplanet/renderer.path"
        binding.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        binding.write_text(str(other) + "\n")
        binding.chmod(0o600)
        self.trace.unlink()

        blocked = self.run_install_v2()
        self.assertEqual(blocked.returncode, 1, blocked.stdout + blocked.stderr)
        self.assertIn("selected formula differs from the saved renderer", blocked.stderr)
        self.assertEqual(binding.read_text(), str(other) + "\n")
        calls = self.trace.read_text().splitlines()
        self.assertEqual(calls, ["brew --prefix --installed blogabe/xplanet/xplanet2"])

        binding.write_text(str(self.v2_prefix / "bin/xplanet2") + "\n")
        before = binding.read_bytes()
        same = self.run_install_v2()
        self.assertEqual(same.returncode, 0, same.stdout + same.stderr)
        self.assertEqual(binding.read_bytes(), before)

    def test_retired_cspice_renderer_gets_the_pinned_switch_guide(self):
        self.prepare_managed_v2_install()
        self.assertEqual(self.run_install_v2().returncode, 0)
        keg = self.base / "opt/xplanet2-cspice"
        shutil.copytree(self.v2_prefix, keg, symlinks=True)
        binding = self.config.parent / ".state/xplanet/renderer.path"
        binding.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        binding.write_text(str(keg / "bin/xplanet2") + "\n")
        binding.chmod(0o600)
        old_keg = {path: path.read_bytes() for path in keg.rglob("*") if path.is_file()}
        old_config = {path: path.read_bytes() for path in self.config.rglob("*") if path.is_file()}
        self.trace.unlink()
        blocked = self.run_install_v2()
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

    def test_fresh_v2_installs_despite_output_from_failed_prefix_lookup(self):
        self.prepare_managed_v2_install()
        (self.config / "launcher.toml").unlink()
        for name in ("xp.def", "xp.conf"):
            (self.config / name).unlink(missing_ok=True)
        self.environment["TM_FAILED_PREFIX_OUTPUT"] = "1"
        result = self.run_install_v2()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("Keeping the installed renderer", result.stdout)
        calls = self.trace.read_text().splitlines()
        self.assertIn("brew install --formula --build-from-source blogabe/xplanet/xplanet2",
                      calls)
        self.assertIn("scene parser checked", calls)
        self.assertIn("setup --defaults", calls)
        self.assertIn('scene = "stock"', (self.config / "launcher.toml").read_text())

    def test_existing_incompatible_v2_refuses_before_python_or_setup(self):
        self.prepare_managed_v2_install()
        self.assertEqual(self.run_install_v2().returncode, 0)
        self.trace.unlink()
        (self.config / "launcher.toml").unlink()
        for name in ("xp.def", "xp.conf"):
            (self.config / name).unlink(missing_ok=True)
        self.environment["TM_OLD_V2"] = "offset"
        result = self.run_install_v2()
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
        self.prepare_managed_v2_install()
        self.assertEqual(self.run_install_v2().returncode, 0)
        self.trace.unlink()
        self.environment["TM_OLD_V2"] = "marker"
        result = self.run_install_v2()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("cannot validate the accent-label scene", result.stderr)
        self.assertIn("brew upgrade blogabe/xplanet/xplanet2", result.stderr)
        calls = self.trace.read_text().splitlines()
        self.assertIn("scene parser checked", calls)
        self.assertNotIn("brew install python", calls)
        self.assertFalse(any(call.startswith("setup ") for call in calls))

    def test_managed_v2_refuses_outside_binary_or_shared_presenter(self):
        for invalid in ("outside binary", "shared presenter"):
            with self.subTest(invalid=invalid):
                shutil.rmtree(self.base / "opt", ignore_errors=True)
                self.trace.unlink(missing_ok=True)
                self.prepare_managed_v2_install()
                if invalid == "outside binary":
                    public = self.v2_prefix / "bin/xplanet2"
                    public.unlink()
                    public.symlink_to(self.prefix / "bin/xplanet")
                else:
                    self._script(self.v2_prefix / "bin/xplanet-desktop", "#!/bin/sh\nexit 0\n")
                result = self.run_install_v2()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("private renderer or presenter layout", result.stderr)
                self.assertNotIn("bound ", self.trace.read_text())

    def test_managed_v2_requires_explicit_toml_opt_in(self):
        result = subprocess.run([str(self.launcher), "install", "--homebrew-v2", "--defaults"],
                                env=self.environment, capture_output=True, text=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("v2 TOML", result.stderr)
        self.assertFalse(self.trace.exists())

    def test_toml_checkout_cannot_accidentally_install_stable(self):
        (self.config / "launcher.toml").write_text("# v2\n")
        result = self.run_install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--homebrew-v2", result.stderr)
        self.assertFalse(self.trace.exists())

    def test_install_fills_blank_public_definition_without_touching_example(self):
        self.prepare_real_setup()
        template = (LEGACY_FIXTURES / "xp.def").read_bytes()
        self.definition.write_bytes(template)
        result = self.run_install("y\ny\nq\n")
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assert_definition_binary(self.prefix / "bin/xplanet")
        self.assertEqual((LEGACY_FIXTURES / "xp.def").read_bytes(), template)
        self.assertEqual(self.calls(), self.expected_brew_calls())

    def test_config_parent_swap_at_replace_prompt_stops_before_write(self):
        self.prepare_real_setup()
        original = self.personal_definition("/prior/xplanet")
        self.definition.write_text(original)
        process = subprocess.Popen([str(self.launcher), "install", "--defaults"], cwd=self.base,
                                   env=self.environment, stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            wait_for_prompt(process, b"No Python package or virtual environment")
            process.stdin.write(b"y\n")
            process.stdin.flush()
            wait_for_prompt(process, b"Installed Xplanet differs from config/xp.def")
            outside = self.base / "outside-config"
            shutil.copytree(self.config, outside)
            self.config.rename(self.root / "config-original")
            self.config.symlink_to(outside, target_is_directory=True)
            process.communicate(b"y\n", timeout=5)
            self.assertEqual(process.returncode, 2)
            self.assertEqual((outside / "xp.def").read_text(), original)
            self.assertEqual(list(outside.glob(".xp.def.*")), [])
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()

    def setUp(self):
        super().setUp()
        scripts = self.root / "scripts"
        scripts.mkdir()
        self.launcher = scripts / "xplanet.sh"
        copy_launcher(self.launcher)
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.prefix = self.base / "formula"
        (self.prefix / "bin").mkdir(parents=True)
        self.trace = self.base / "trace"
        self.config = self.root / "config"
        self.config.mkdir()
        (self.config / "xp.conf").write_text("[earth]\n")
        self.definition = self.config / "xp.def"
        self.definition.write_text(
            f"XPLANET_BIN={shlex.quote(str(self.prefix / 'bin/xplanet'))}\n"
            "EARTH_MAP_PRE=world/world\n")
        self._script(
            self.bin / "brew",
            '#!/bin/sh\n'
            'printf "brew %s\\n" "$*" >> "$TM_TRACE"\n'
            + INSTALL_BREW_FIXTURE +
            'if [ "$1" = "--prefix" ]; then printf "%s\\n" "$TM_PREFIX"; fi\n'
            'if [ "$TM_FAIL" = "$1" ]; then exit 17; fi\n'
            'if [ "$TM_FAIL" = "install-python" ] && [ "$1 $2" = "install python" ]; then exit 17; fi\n'
            'exit 0\n')
        self._script(
            self.prefix / "bin/xplanet",
            '#!/bin/sh\n'
            'printf "xplanet %s\\n" "$*" >> "$TM_TRACE"\n'
            'exit "$TM_XPLANET_EXIT"\n')
        self._script(
            scripts / "xp-setup.sh",
            '#!/bin/sh\n'
            'printf "setup %s\\n" "$*" >> "$TM_TRACE"\n'
            'exit "$TM_SETUP_EXIT"\n')
        self.environment = {
            **os.environ,
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "TM_TRACE": str(self.trace),
            "TM_PREFIX": str(self.prefix),
            "TM_FAIL": "",
            "TM_XPLANET_EXIT": "0",
            "TM_SETUP_EXIT": "0",
        }

    def personal_definition(self, binary):
        return (LEGACY_FIXTURES / "xp.def").read_text().replace(
            "XPLANET_BIN=\n", "XPLANET_BIN=" + shlex.quote(str(binary)) + "\n")

    def assert_definition_binary(self, expected):
        actual = subprocess.run(['/bin/zsh', '-c',
            'project_root=$1; source "$2"; print -r -- "$XPLANET_BIN"',
            'fixture', str(self.root), str(self.definition)],
            capture_output=True, text=True, timeout=3)
        self.assertEqual(actual.returncode, 0, actual.stderr)
        self.assertEqual(actual.stdout.strip(), str(expected))

    def prepare_real_setup(self):
        for name in ("xp.def", "xp.conf", "totalmarker", "earth"):
            example = ("config/totalmarker.example.toml" if name == "totalmarker"
                       else f"config/{name}.example")
            source = LEGACY_FIXTURES / name if name in ("xp.def", "xp.conf") else PROJECT / example
            shutil.copy2(source, self.root / example)
        scripts = self.root / "scripts"
        shutil.copy2(PROJECT / "scripts/xp-setup.sh", scripts / "xp-setup.sh")
        runner = scripts / "run-totalmarker"
        self._script(runner, '#!/bin/sh\n'
                     'if [ "$1" = --python-path ]; then printf "%s\\n" "$TM_PYTHON"; exit 0; fi\n'
                     'exit 42\n')
        self.environment["TM_PYTHON"] = sys.executable

    @staticmethod
    def _script(path, content):
        path.write_text(content)
        path.chmod(0o755)

    def run_install(self, answers="", *, legacy=False, **environment):
        return subprocess.run(
            [str(self.launcher), "install", *(["--legacy-1.6"] if legacy else []), "--defaults"],
            cwd=self.base, env={**self.environment, **environment}, input=answers,
            text=True, capture_output=True, timeout=5)

    def calls(self):
        return self.trace.read_text().splitlines() if self.trace.exists() else []

    def expected_brew_calls(self):
        return [
            "brew tap blogabe/xplanet",
            "brew trust --formula blogabe/xplanet/xplanet",
            "brew --prefix --installed blogabe/xplanet/xplanet",
            "brew --repository blogabe/xplanet",
            "brew info --json=v2 --formula blogabe/xplanet/xplanet",
            "brew install --formula --build-from-source blogabe/xplanet/xplanet",
            "brew --prefix --installed blogabe/xplanet/xplanet",
            "brew install python",
            "brew --prefix blogabe/xplanet/xplanet",
        ]

    def test_success_enters_setup_without_invoking_any_wallpaper_setter(self):
        result = self.run_install(TM_SETUP_EXIT="37", TM_XPLANET_EXIT="53")
        self.assertEqual(result.returncode, 37, result.stderr)
        self.assertEqual(self.calls(), self.expected_brew_calls() + ["setup "])
        self.assertNotIn("desktop background", result.stdout)

    def test_trust_failure_stops_before_install_and_setup(self):
        result = self.run_install(TM_FAIL="trust")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Could not trust", result.stderr)
        self.assertEqual(self.calls(), self.expected_brew_calls()[:2])

    def test_python_failure_stops_before_setup(self):
        result = self.run_install(TM_FAIL="install-python")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.calls(), self.expected_brew_calls()[:8])

    def test_existing_config_requires_explicit_replacement(self):
        self.prepare_real_setup()
        original = self.personal_definition("/my/current/xplanet")
        self.definition.write_text(original)
        result = self.run_install("y\nn\n")
        self.assertEqual(result.returncode, 2)
        self.assertIn("Kept config/xp.def unchanged", result.stderr)
        self.assertEqual(self.definition.read_text(), original)
        self.assertEqual(self.calls(), self.expected_brew_calls())

        self.trace.unlink()
        (self.prefix / "INSTALL_RECEIPT.json").unlink(missing_ok=True)
        result = self.run_install("y\ny\nq\n")
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assert_definition_binary(self.prefix / "bin/xplanet")
        normalize = lambda text: re.sub(r'^XPLANET_BIN=.*$', 'XPLANET_BIN=<chosen>', text, flags=re.M)
        self.assertEqual(normalize(self.definition.read_text()), normalize(original))
        self.assertEqual(self.calls(), self.expected_brew_calls())

    def test_legacy_install_without_local_template_stops_before_homebrew(self):
        self.prepare_real_setup()
        self.definition.unlink()
        (self.config / "xp.def.example").unlink()
        result = self.run_install("y\n", legacy=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("config/xp.def", result.stderr)
        self.assertIn("separate 1.6.2 checkout", result.stderr)
        self.assertEqual(self.calls(), [])

    def test_missing_config_is_deferred_to_confirmed_setup(self):
        self.definition.unlink()
        shutil.copy2(LEGACY_FIXTURES / "xp.def", self.config / "xp.def.example")
        result = self.run_install("n\n", legacy=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.definition.exists())  # The setup fixture is a stub.
        self.assertEqual(self.calls(), self.expected_brew_calls() + ["setup "])

    def test_install_to_real_setup_bootstraps_only_after_confirmation(self):
        self.definition.unlink()
        (self.config / "xp.conf").unlink()
        for name in ("xp.def", "xp.conf", "totalmarker", "earth"):
            example = ("config/totalmarker.example.toml" if name == "totalmarker"
                       else f"config/{name}.example")
            source = LEGACY_FIXTURES / name if name in ("xp.def", "xp.conf") else PROJECT / example
            shutil.copy2(source, self.root / example)
        scripts = self.root / "scripts"
        shutil.copy2(PROJECT / "scripts/xp-setup.sh", scripts / "xp-setup.sh")
        runner = scripts / "run-totalmarker"
        self._script(runner, '#!/bin/sh\n'
                     'if [ "$1" = --python-path ]; then printf "%s\n" "$TM_PYTHON"; exit 0; fi\n'
                     'exit 42\n')
        self.environment["TM_PYTHON"] = sys.executable
        declined = self.run_install("n\n", legacy=True)
        self.assertEqual(declined.returncode, 3, declined.stderr)
        for name in ("xp.def", "xp.conf", "totalmarker.toml", "earth"):
            self.assertFalse((self.config / name).exists(), name)
        self.trace.unlink()
        (self.prefix / "INSTALL_RECEIPT.json").unlink(missing_ok=True)
        accepted = self.run_install("y\nq\n", legacy=True)
        self.assertEqual(accepted.returncode, 3, accepted.stderr)
        self.assert_definition_binary(self.prefix / "bin/xplanet")
        self.assertEqual((self.config / "xp.conf").read_bytes(),
                         (self.config / "xp.conf.example").read_bytes())
        self.assertTrue((self.config / "totalmarker.toml").is_file())
        self.assertTrue((self.config / "earth").is_file())
        self.assertEqual(self.calls(), self.expected_brew_calls())

    def test_new_homebrew_python_survives_install_handoff_and_fresh_shell(self):
        self.prepare_real_setup()
        self.definition.write_text(self.personal_definition(f"{self.prefix}/bin/xplanet"))
        scripts = self.root / "scripts"
        shutil.copy2(PROJECT / "scripts/run-totalmarker", scripts / "run-totalmarker")
        brew_prefix = self.base / "Homebrew prefix with spaces"
        (brew_prefix / "bin").mkdir(parents=True)
        selected = brew_prefix / "bin/python3"
        self.assertFalse(selected.exists())
        self._script(self.bin / "python3", "#!/bin/sh\nexit 1\n")
        (self.bin / "dirname").symlink_to("/usr/bin/dirname")
        (self.bin / "grep").symlink_to("/usr/bin/grep")
        (self.bin / "readlink").symlink_to("/usr/bin/readlink")
        self._script(self.bin / "brew",
                     '#!/bin/sh\n'
                     'printf "brew %s\\n" "$*" >> "$TM_TRACE"\n'
                     + INSTALL_BREW_FIXTURE +
                     'if [ "$1" = --prefix ]; then\n'
                     '  if [ "$#" -eq 1 ]; then printf "%s\\n" "$TM_BREW_PREFIX";\n'
                     '  else printf "%s\\n" "$TM_PREFIX"; fi\n'
                     '  exit 0\n'
                     'fi\n'
                     'if [ "$1 $2" = "install python" ]; then\n'
                     '  ln -sf "$TM_PYTHON" "$TM_BREW_PREFIX/bin/python3"\n'
                     'fi\n'
                     'exit 0\n')
        for name in ("ln", "cat", "mkdir", "chmod", "rm", "mktemp", "cp", "shasum"):
            tool = self.bin / name
            if not tool.exists():
                tool.symlink_to(shutil.which(name))
        fixture_home = self.base / "home"
        fixture_home.mkdir(exist_ok=True)
        self.environment.update(PATH=str(self.bin), HOME=str(fixture_home),
                                TM_BREW_PREFIX=str(brew_prefix), TM_PYTHON=sys.executable)
        self.environment.pop("TOTALMARKER_PYTHON", None)
        installed = self.run_install("y\nq\n")
        self.assertEqual(installed.returncode, 3, installed.stderr)
        self.assertTrue(selected.is_symlink())
        self.assertIn(f"TotalMarker will use {selected}", installed.stdout)
        self.assertIn("brew --prefix", self.calls())
        standalone = subprocess.run([str(self.launcher), "setup"], cwd=self.base,
                                    env=self.environment, input="y\nq\n",
                                    text=True, capture_output=True, check=False)
        self.assertEqual(standalone.returncode, 3, standalone.stderr)
        self.assertIn(f"TotalMarker will use {selected}", standalone.stdout)
        bad_override = self.run_install("n\n", TOTALMARKER_PYTHON=str(self.base / "missing-python"))
        self.assertEqual(bad_override.returncode, 2)
        self.assertIn("TOTALMARKER_PYTHON is not an executable", bad_override.stderr)

    def test_install_rejects_setup_options(self):
        result = subprocess.run(
            [str(self.launcher), "install", "--check"], cwd=self.base,
            env=self.environment, text=True, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.calls(), [])

    def test_noninteractive_install_requires_explicit_choices_before_renderer_build(self):
        result = subprocess.run([str(self.launcher), "install"], cwd=self.base,
                                env=self.environment, input="", capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("requires --defaults", result.stderr)
        self.assertFalse(any(call.startswith("brew install") for call in self.calls()))

    def test_explicit_feature_choices_reach_brew_and_receipt(self):
        result = subprocess.run([str(self.launcher), "install", "--with-cspice", "--without-giflib"],
                                cwd=self.base, env=self.environment, input="n\n",
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        build = next(call for call in self.calls() if call.startswith("brew install --formula"))
        self.assertIn("--with-cspice", build)
        self.assertIn("--without-giflib", build)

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
