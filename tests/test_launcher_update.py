"""Repository and formula refresh tests use only local Git and fake brew."""
import json
import signal
import time
import os
import shlex
import shutil
import subprocess
import sys

from .build_options_support import FORMULA_JSON
from .support import copy_launcher, Sandbox, stub_desktop_launchctl, SWITCH_GUIDE


class LauncherUpdateTests(Sandbox):
    def setUp(self):
        super().setUp()
        self.remote = self.base / "remote.git"
        self.publisher = self.base / "publisher"
        self.launcher = self.root / "scripts/xplanet.sh"
        self.launcher.parent.mkdir()
        copy_launcher(self.launcher, desktop=True)
        (self.root / ".gitignore").write_text("cache/\n")
        (self.root / "tracked.txt").write_text("original\n")
        self.environment = {
            **os.environ, "HOME": str(self.base), "ZDOTDIR": str(self.base), "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
        }
        self.git(self.base, "init", "--bare", str(self.remote))
        self.git(self.root, "init", "-b", "main")
        self.identity(self.root)
        self.git(self.root, "add", ".")
        self.git(self.root, "commit", "-m", "base")
        self.git(self.root, "remote", "add", "origin", str(self.remote))
        self.git(self.root, "push", "-u", "origin", "main")
        self.git(self.base, "clone", "--branch", "main", str(self.remote),
                 str(self.publisher))
        self.identity(self.publisher)
        self.prepare_formula_fixture()
        self.prepare_renderer_fixture()
        stub_desktop_launchctl(self.launcher.parent, self.fake_bin)

    def prepare_formula_fixture(self):
        self.tap = self.base / "homebrew-xplanet"
        self.tap.mkdir()
        self.git(self.tap, "init", "-b", "main")
        self.identity(self.tap)
        self.formula = self.tap / "xplanet.rb"
        self.formula.write_text("class Xplanet < Formula\n  revision 99\nend\n")
        self.git(self.tap, "add", self.formula.name)
        self.git(self.tap, "commit", "-m", "initial formula")
        self.prefix = self.base / "opt/xplanet"
        self.prefix.mkdir(parents=True)
        self.receipt = self.prefix / "INSTALL_RECEIPT.json"
        self.write_receipt(self.git(self.tap, "rev-parse", "HEAD"))
        self.trace = self.base / "brew-calls.jsonl"
        self.fake_bin = self.base / "fake-bin"
        self.fake_bin.mkdir()
        brew = self.fake_bin / "brew"
        brew.write_text("#!" + sys.executable + "\n" + r"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
args = sys.argv[1:]
with open(os.environ["TM_BREW_TRACE"], "a") as trace:
    trace.write(json.dumps(args) + "\n")
tap = Path(os.environ["TM_BREW_TAP"])
prefix = Path(os.environ["TM_BREW_PREFIX"])
if args == ["info", "--json=v2", "--formula", "blogabe/xplanet/xplanet"]:
    print(os.environ["TM_FORMULA_INFO"])
    sys.exit(0)
if args == ["update"]:
    if selector := os.environ.get("TM_BREW_ADDS_SELECTION"):
        Path(selector).write_text("old\n")
    sys.exit(int(os.environ.get("TM_BREW_UPDATE_EXIT", "0")))
if args == ["--repository", "blogabe/xplanet"]:
    if os.environ.get("TM_BREW_TAP_MISSING") == "1":
        sys.exit(1)
    print(tap)
elif args == ["--prefix", "--installed", "blogabe/xplanet/xplanet"]:
    print(prefix)
elif args == ["formula", "blogabe/xplanet/xplanet"]:
    print(tap / "xplanet.rb")
elif args[:4] == ["reinstall", "--formula", "--build-from-source",
                 "blogabe/xplanet/xplanet"]:
    if ready := os.environ.get("TM_BREW_REBUILD_READY"):
        import signal
        import time
        Path(ready).touch()
        if resume := os.environ.get("TM_BREW_REBUILD_RESUME"):
            while not Path(resume).exists():
                time.sleep(0.01)
        else:
            signal.pause()
            sys.exit(99)
    if os.environ.get("TM_BREW_REINSTALL_FAIL") == "1":
        if os.environ.get("TM_BREW_REMOVE_RENDERER") == "1":
            (prefix / "bin/xplanet").unlink()
        if os.environ.get("TM_BREW_EDIT_CHECKOUT") == "1":
            Path(os.environ["TM_UPDATE_ROOT"], "tracked.txt").write_text("local edit\n")
        sys.exit(1)
    receipt = prefix / "INSTALL_RECEIPT.json"
    data = json.loads(receipt.read_text())
    data["source"]["tap_git_head"] = subprocess.check_output(
        ["git", "-C", str(tap), "rev-parse", "HEAD"], text=True).strip()
    data["used_options"] = [] if os.environ.get("TM_BREW_LOSE_OPTIONS") else args[4:]
    receipt.write_text(json.dumps(data))
    if replacement := os.environ.get("TM_BREW_REINSTALL_RENDERER"):
        source = Path(replacement)
        shutil.copy2(source, prefix / "bin/xplanet")
        shutil.copy2(source.with_name("xplanet-desktop"), prefix / "bin/xplanet-desktop")
    with open(os.environ["TM_EVENT_TRACE"], "a") as events:
        events.write("reinstall\n")
else:
    sys.exit(4)
""")
        brew.chmod(0o700)
        self.environment.update({
            "PATH": f"{self.fake_bin}:/usr/bin:/bin",
            "TM_BREW_TRACE": str(self.trace),
            "TM_BREW_TAP": str(self.tap),
            "TM_BREW_PREFIX": str(self.prefix),
            "TM_UPDATE_ROOT": str(self.root),
            "TM_FORMULA_INFO": FORMULA_JSON,
        })

    def prepare_renderer_fixture(self):
        self.running = self.base / "running.json"
        self.running.write_text("[]")
        self.events = self.base / "renderer-events.txt"
        self.mock_renderer = self.base / "mock-xplanet"
        self.mock_renderer.write_text(
            '#!/bin/sh\nif [ "$1" = -version ]; then printf "Compiled with support for:\\n\\tGIF\\n\\tJPEG\\n\\tPNG\\n\\tTIFF\\nFrame pipe: 1\\n"; exit 0; fi\n'
            'printf "start\\n" >> "$TM_EVENT_TRACE"\n')
        self.mock_renderer.chmod(0o700)
        helper = self.mock_renderer.with_name("xplanet-desktop")
        helper.write_text('#!/bin/sh\nrenderer="$1"; shift 6; exec "$renderer" "$@"\n')
        helper.chmod(0o700)
        (self.prefix / "bin").mkdir()
        shutil.copy2(self.mock_renderer, self.prefix / "bin/xplanet")
        shutil.copy2(helper, self.prefix / "bin/xplanet-desktop")
        config = self.root / "config"
        config.mkdir()
        (config / "xp.conf").write_text("# fixture\n")
        (config / "xp.def").write_text(
            "XPLANET_BIN=" + shlex.quote(str(self.mock_renderer)) + "\n"
            "XPLANET_HOME=" + shlex.quote(str(self.root)) + "\n"
            "XPLANET_CONFIG=" + shlex.quote(str(config)) + "\n"
            "XPLANET_PROJECTION=lambert\n"
            "XPLANET_LONGITUDE=-118\n")
        process_stub = "#!" + sys.executable + "\n" + """
import json
import os
from pathlib import Path
import sys
name = Path(sys.argv[0]).name
args = sys.argv[1:]
path = Path(os.environ["TM_RUNNING_PIDS"])
pids = json.loads(path.read_text())
if name == "pgrep":
    if os.environ.get("TM_PGREP_FAIL") == "1":
        sys.exit(2)
    if args[:3] != ["-u", str(os.geteuid()), "-x"]:
        sys.exit(4)
    if args[3:] != ["xplanet"]: sys.exit(1)
    for pid in pids:
        print(pid)
    sys.exit(0 if pids else 1)
if name == "kill":
    pid = args[-1]
    if args[0] == "-0":
        sys.exit(0 if pid in pids else 1)
    if os.environ.get("TM_KILL_FAIL") == "1":
        sys.exit(1)
    with open(os.environ["TM_EVENT_TRACE"], "a") as events:
        events.write("TERM " + pid + "\\n")
    pids.remove(pid)
    path.write_text(json.dumps(pids))
    sys.exit(0)
sys.exit(4)
"""
        for name in ("pgrep", "kill"):
            stub = self.fake_bin / name
            stub.write_text(process_stub)
            stub.chmod(0o700)
        sleep = self.fake_bin / "sleep"
        sleep.write_text("#!/bin/sh\nexit 0\n")
        sleep.chmod(0o700)
        self.environment.update({
            "TM_RUNNING_PIDS": str(self.running),
            "TM_EVENT_TRACE": str(self.events),
        })

    def write_receipt(self, commit, *, tap="blogabe/xplanet",
                      options=("--with-cspice", "--without-giflib")):
        self.receipt.write_text(json.dumps({
            "source": {"tap": tap, "tap_git_head": commit,
                       "path": str(self.formula)},
            "used_options": list(options),
        }))

    def change_formula(self):
        self.formula.write_text(
            f"class {'Xplanet2' if self.formula.name == 'xplanet2.rb' else 'Xplanet'} < Formula\n  revision 99\n"
            "  patch do\n    sha256 'updated-pin'\n  end\nend\n")
        self.git(self.tap, "add", self.formula.name)
        self.git(self.tap, "commit", "-m", "change patch pin without revision bump")

    def brew_calls(self):
        if not self.trace.exists():
            return []
        return [json.loads(line) for line in self.trace.read_text().splitlines()]

    def git(self, directory, *args):
        return subprocess.run(
            ["git", *args], cwd=directory, env=self.environment,
            text=True, capture_output=True, check=True, timeout=5).stdout.strip()

    def identity(self, directory):
        self.git(directory, "config", "user.name", "Fixture")
        self.git(directory, "config", "user.email", "fixture@example.invalid")

    def publish(self, relative, content):
        path = self.publisher / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        self.git(self.publisher, "add", "-f", relative)
        self.git(self.publisher, "commit", "-m", f"add {relative}")
        self.git(self.publisher, "push", "origin", "main")

    def update(self, *arguments, **overrides):
        return subprocess.run(
            [str(self.launcher), "update", *arguments], cwd=self.base,
            env={**self.environment, **overrides},
            text=True, capture_output=True, timeout=10)

    def prepare_managed_v2(self):
        config = self.root / "config"
        (config / "launcher.toml").write_text("# explicit v2 checkout\n")
        self.stable_prefix = self.prefix
        self.prefix = self.base / "opt/xplanet2"
        self.receipt = self.prefix / "INSTALL_RECEIPT.json"
        self.environment["TM_BREW_PREFIX"] = str(self.prefix)
        (self.prefix / "libexec/bin").mkdir(parents=True)
        (self.prefix / "bin").mkdir()
        binary = self.prefix / "libexec/bin/xplanet2"
        binary.write_text("""#!/bin/sh
if [ "$1" = --launcher-policy-v1 ]; then
  printf 'policy\t1\nscene\tscene.toml\nlive\tfalse\ntransport\tone-shot\n'
  [ -z "${TM_V2_POLICY_RENDERER:-}" ] || printf 'renderer\\t%s\\n' "$TM_V2_POLICY_RENDERER"
else
  printf 'Xplanet 0.1.0 (Rust renderer)\nFrame pipe: 1\n'
fi
""")
        binary.chmod(0o700)
        shutil.copy2(self.stable_prefix / "bin/xplanet-desktop",
                     self.prefix / "libexec/bin/xplanet-desktop")
        (self.prefix / "bin/xplanet2").symlink_to("../libexec/bin/xplanet2")
        brew = self.fake_bin / "brew"
        text = brew.read_text().replace("blogabe/xplanet/xplanet", "blogabe/xplanet/xplanet2")
        text = text.replace('"xplanet.rb"', '"xplanet2.rb"').replace(
            'prefix / "bin/xplanet"', 'prefix / "libexec/bin/xplanet2"'
        ).replace('prefix / "bin/xplanet-desktop"', 'prefix / "libexec/bin/xplanet-desktop"')
        brew.write_text(text)
        self.formula = self.tap / "xplanet2.rb"
        self.formula.write_text("class Xplanet2 < Formula\nend\n")
        self.git(self.tap, "add", self.formula.name)
        self.git(self.tap, "commit", "-m", "stage opt-in formula")
        self.write_receipt(self.git(self.tap, "rev-parse", "HEAD"), options=())
        self.environment["TM_FORMULA_INFO"] = json.dumps({"formulae": [
            {"full_name": "blogabe/xplanet/xplanet2", "options": []}
        ]})

    def test_opted_in_checkout_never_falls_through_to_stable_update(self):
        self.prepare_managed_v2()
        result = self.update()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--homebrew-v2", result.stderr)
        self.assertEqual(self.brew_calls(), [])

    def test_missing_managed_v2_never_uses_stable_or_path(self):
        self.prepare_managed_v2()
        brew = self.fake_bin / "brew"
        script = brew.read_text()
        a = 'elif args == ["--prefix", "--installed", "blogabe/xplanet/xplanet2"]:\n    print(prefix)'
        self.assertIn(a, script)
        brew.write_text(script.replace(a, a.rsplit("    ", 1)[0] + "    sys.exit(1)"))
        result = self.update("--homebrew-v2")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not installed", result.stderr)
        self.assertFalse(any("blogabe/xplanet/xplanet" in args for args in self.brew_calls()))
        self.assertFalse(any("reinstall" in args for args in self.brew_calls()))

    def test_managed_v2_refresh_uses_distinct_formula_and_empty_flags(self):
        self.prepare_managed_v2()
        stable = (self.tap / "xplanet.rb").read_bytes()
        stable_keg = [
            self.stable_prefix / path
            for path in ("bin/xplanet", "bin/xplanet-desktop", "INSTALL_RECEIPT.json")
        ]
        stable_bytes = [path.read_bytes() for path in stable_keg]
        self.change_formula()
        self.publish("new.txt", "upstream\n")
        # Fresh package provenance and sync should each refer to the same v2 lane.
        result = self.update("--homebrew-v2", "--keep-options")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(["reinstall", "--formula", "--build-from-source",
                       "blogabe/xplanet/xplanet2"], self.brew_calls())
        self.assertFalse(any("blogabe/xplanet/xplanet" in args for args in self.brew_calls()))
        self.assertEqual((self.tap / "xplanet.rb").read_bytes(), stable)
        self.assertEqual([path.read_bytes() for path in stable_keg], stable_bytes)
        self.assertEqual((self.root / "new.txt").read_text(), "upstream\n")

    def test_retired_cspice_formula_is_refused_without_changes(self):
        # 2.2.0 also shipped as xplanet2-cspice. Its keg is no longer supported:
        # neither a saved binding nor its old option may update anything.
        self.prepare_managed_v2()
        keg = self.base / "opt/xplanet2-cspice"
        shutil.copytree(self.prefix, keg, symlinks=True)
        receipt = keg / "INSTALL_RECEIPT.json"
        receipt.write_text(receipt.read_text().replace("xplanet2.rb", "xplanet2-cspice.rb"))
        binding = self.root / ".state/xplanet/renderer.path"
        binding.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        binding.write_text(str(keg / "bin/xplanet2") + "\n")
        binding.chmod(0o600)
        old_binding = binding.read_bytes()
        old_keg = {path: path.read_bytes() for path in keg.rglob("*") if path.is_file()}
        old_head = self.git(self.root, "rev-parse", "HEAD")
        self.publish("new.txt", "upstream\n")
        for arguments, message in (
            (("--keep-options",), SWITCH_GUIDE),
            (("--homebrew-v2", "--keep-options"), "renderer binding differs from the selected xplanet2 keg"),
            (("--homebrew-v2-cspice", "--keep-options"), "Expected --defaults, --keep-options"),
        ):
            with self.subTest(arguments=arguments):
                result = self.update(*arguments)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn(message, result.stderr)
                self.assertEqual(binding.read_bytes(), old_binding)
                self.assertEqual({path: path.read_bytes() for path in old_keg}, old_keg)
                self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), old_head)
                self.assertFalse(any(call[0] in ("install", "reinstall", "upgrade")
                                     for call in self.brew_calls()))

    def test_bare_update_uses_bound_formula(self):
        self.prepare_managed_v2()
        binding = self.root / ".state/xplanet/renderer.path"
        binding.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        binding.write_text(str(self.prefix / "bin/xplanet2") + "\n")
        binding.chmod(0o600)
        stable = (self.stable_prefix / "bin/xplanet").read_bytes()
        self.change_formula()
        self.publish("new.txt", "upstream\n")
        result = self.update("--keep-options")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        installs = [args for args in self.brew_calls() if args[0] == "reinstall"]
        self.assertEqual(installs, [["reinstall", "--formula", "--build-from-source",
                                     "blogabe/xplanet/xplanet2"]])
        self.assertEqual((self.stable_prefix / "bin/xplanet").read_bytes(), stable)

    def test_managed_v2_accepts_equivalent_global_bin_link_for_binding_and_policy(self):
        self.prepare_managed_v2()
        public = self.base / "merged-bin/xplanet2"
        public.parent.mkdir()
        public.symlink_to(self.prefix / "bin/xplanet2")
        binding = self.root / ".state/xplanet/renderer.path"
        binding.parent.mkdir(parents=True)
        binding.write_text(str(public) + "\n")
        binding.chmod(0o600)
        result = self.update(
            "--homebrew-v2", "--keep-options", TM_V2_POLICY_RENDERER=str(public),
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(binding.read_text(), str(public) + "\n")
        result = self.update(
            "--homebrew-v2", "--keep-options",
            TM_V2_POLICY_RENDERER=str(self.stable_prefix / "bin/xplanet"),
        )
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("renderer.path conflicts", result.stderr)
        self.assertEqual(binding.read_text(), str(public) + "\n")

    def test_managed_v2_update_refuses_nonprivate_presenter_before_rebuild(self):
        self.prepare_managed_v2()
        helper = self.prefix / "libexec/bin/xplanet-desktop"
        helper.unlink()
        helper.symlink_to(self.stable_prefix / "bin/xplanet-desktop")
        self.change_formula()
        self.publish("new.txt", "upstream\n")
        before = self.git(self.root, "rev-parse", "HEAD")
        result = self.update("--homebrew-v2", "--keep-options")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("private renderer or presenter layout", result.stderr)
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), before)
        self.assertFalse(any(call[0] == "reinstall" for call in self.brew_calls()))

    def test_managed_v2_does_not_consume_private_rc1_recovery_record(self):
        self.prepare_managed_v2()
        start = self.git(self.root, "rev-parse", "HEAD")
        self.publish("new.txt", "upstream\n")
        target = self.git(self.publisher, "rev-parse", "HEAD")
        record = self.root / ".git/xplanet-update-recovery"
        saved = f"2\nmain\n{start}\n{target}\nunavailable\nblogabe/xplanet/xplanet@2\n"
        record.write_text(saved)
        result = self.update("--homebrew-v2", "--keep-options")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("recovery record does not match", result.stderr)
        self.assertEqual(record.read_text(), saved)
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), start)
        self.assertEqual(self.brew_calls(), [])

    def test_managed_v2_selected_scene_unchanged_recipe_does_not_touch_desktop(self):
        self.prepare_managed_v2()
        selector = self.root / "config/desktop-v2.scene"
        selector.write_text("native selection fixture")
        self.running.write_text(json.dumps(["101"]))
        before = self.receipt.read_bytes()
        result = self.update("--homebrew-v2", "--keep-options")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("formula unchanged", result.stdout)
        self.assertEqual(self.receipt.read_bytes(), before)
        self.assertEqual(selector.read_text(), "native selection fixture")
        self.assertFalse(self.events.exists())
        self.assertFalse(any(call[0] == "reinstall" for call in self.brew_calls()))

    def prepare_selected_upgrade(self, **metadata):
        """A selected scene, a 2.2.4 keg behind opt, and a changed formula."""
        self.prepare_managed_v2()
        rack = self.base / "Cellar/xplanet2"
        rack.mkdir(parents=True)
        self.old_keg, self.new_keg = rack / "2.2.4", rack / "2.2.5"
        self.prefix.rename(self.old_keg)
        self.prefix.symlink_to(self.old_keg)
        self.selector = self.root / "config/desktop-v2.scene"
        self.selector.write_text("native selection fixture")
        self.kept = [self.selector] + [
            self.old_keg / path for path in
            ("INSTALL_RECEIPT.json", "libexec/bin/xplanet2", "libexec/bin/xplanet-desktop")
        ]
        self.kept_state = self.snapshot()
        formula = {"full_name": "blogabe/xplanet/xplanet2", "options": [], "outdated": True,
                   "versions": {"stable": "2.2.5"}, "revision": 0, **metadata}
        self.environment.update(TM_FORMULA_INFO=json.dumps({"formulae": [formula]}),
                                TM_NEW_KEG=str(self.new_keg), TM_SELECTOR=str(self.selector))
        brew = self.fake_bin / "brew"
        brew.write_text(brew.read_text().replace("else:\n    sys.exit(4)\n", """\
elif args == ["upgrade", "--formula", "--build-from-source", "blogabe/xplanet/xplanet2"]:
    if os.environ.get("HOMEBREW_NO_INSTALL_CLEANUP") != "1":
        sys.exit(5)
    # The old keg must be protected before Homebrew can unlink it.
    if os.environ["TM_SELECTOR"] not in (prefix.resolve() / ".keepme").read_text().splitlines():
        sys.exit(6)
    if ready := os.environ.get("TM_BREW_REBUILD_READY"):
        import signal
        import time
        Path(ready).touch()
        if resume := os.environ.get("TM_BREW_REBUILD_RESUME"):
            while not Path(resume).exists():
                time.sleep(0.01)
        else:
            signal.pause()
            sys.exit(99)
    if os.environ.get("TM_BREW_REINSTALL_FAIL") == "1":
        sys.exit(1)
    old, new = prefix.resolve(), Path(os.environ["TM_NEW_KEG"])
    shutil.copytree(old, new, symlinks=True, ignore=shutil.ignore_patterns(".keepme"))
    receipt = new / "INSTALL_RECEIPT.json"
    data = json.loads(receipt.read_text())
    data["source"]["tap_git_head"] = subprocess.check_output(
        ["git", "-C", str(tap), "rev-parse", "HEAD"], text=True).strip()
    receipt.write_text(json.dumps(data))
    prefix.unlink()
    prefix.symlink_to(new)
    if os.environ.get("TM_BREW_BREAK_OLD_KEG") == "1":
        (old / "libexec/bin/xplanet2").write_text("#!/bin/sh\\nexit 1\\n")
    if os.environ.get("TM_BREW_FAIL_AFTER_LINK") == "1":
        sys.exit(1)
else:
    sys.exit(4)
"""))
        pgrep = self.fake_bin / "pgrep"
        pgrep.write_text(pgrep.read_text().replace('["xplanet"]', '["xplanet2"]'))
        self.change_formula()
        self.publish("new.txt", "upstream\n")
        self.running.write_text(json.dumps(["101"]))
        self.head = self.git(self.root, "rev-parse", "HEAD")
        self.target = self.git(self.publisher, "rev-parse", "HEAD")

    def snapshot(self):
        # The native receipt binds file identity too, not only the bytes.
        return [(path.read_bytes(), path.lstat()[:2], path.lstat().st_ctime_ns) for path in self.kept]

    def assert_scene_and_desktop_kept(self):
        self.assertEqual(self.snapshot(), self.kept_state)
        self.assertEqual(json.loads(self.running.read_text()), ["101"])
        self.assertFalse(self.events.exists())
        self.assertFalse(any(call[0] == "reinstall" for call in self.brew_calls()))

    def test_selected_scene_upgrade_keeps_old_keg_receipt_and_desktop(self):
        self.prepare_selected_upgrade()
        result = self.update("--homebrew-v2", "--keep-options")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_scene_and_desktop_kept()
        self.assertEqual(self.prefix.resolve(), self.new_keg)
        self.assertEqual((self.old_keg / ".keepme").read_text(), f"{self.selector}\n")
        self.assertIn(f"kept at {self.old_keg}", result.stdout)
        self.assertIn("Review desktop Apply", result.stdout)
        self.assertIn("The desktop was not restarted", result.stdout)
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), self.target)
        self.assertFalse((self.root / ".git/xplanet-update-recovery").exists())

    def test_selected_scene_failed_or_cancelled_upgrade_restores_launcher(self):
        self.prepare_selected_upgrade()
        keepme = self.old_keg / ".keepme"
        keepme.write_text("/another/checkout/config/desktop-v2.scene")
        result = self.update("--homebrew-v2", "--keep-options", TM_BREW_REINSTALL_FAIL="1")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("restored the previous launcher", result.stderr)
        for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=signum):
                (self.base / "rebuilding").unlink(missing_ok=True)
                status, _, error = self.interrupt_rebuild(
                    signum, arguments=("--homebrew-v2", "--keep-options"))
                self.assertEqual(status, 128 + signum, error)
                self.assertIn("restored the previous launcher", error)
        self.assert_scene_and_desktop_kept()
        self.assertEqual(self.prefix.resolve(), self.old_keg)
        self.assertEqual(keepme.read_text(),
                         f"/another/checkout/config/desktop-v2.scene\n{self.selector}\n")
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), self.head)

    def test_selected_scene_upgrade_failing_after_link_still_keeps_old_keg(self):
        self.prepare_selected_upgrade()
        result = self.update("--homebrew-v2", "--keep-options", TM_BREW_FAIL_AFTER_LINK="1")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn(f"Its renderer is kept at {self.old_keg}", result.stderr)
        self.assertIn("Homebrew no longer links that version", result.stderr)
        self.assertNotIn("restored the previous launcher", result.stderr)
        self.assert_scene_and_desktop_kept()
        self.assertTrue((self.old_keg / ".keepme").is_file())
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), self.target)
        # As documented, a second update accepts what Homebrew installed.
        result = self.update("--homebrew-v2", "--keep-options")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((self.root / ".git/xplanet-update-recovery").exists())
        self.assert_scene_and_desktop_kept()

    def test_selected_scene_adds_to_existing_keepme_references(self):
        self.prepare_selected_upgrade()
        other = "/another/checkout/config/desktop-v2.scene"
        keepme = self.old_keg / ".keepme"
        for before, after in (
            ("", f"{self.selector}\n"),
            (f"{other}\n", f"{other}\n{self.selector}\n"),
            (other, f"{other}\n{self.selector}\n"),
            (f"{self.selector}\n{other}", f"{self.selector}\n{other}"),
        ):
            with self.subTest(before=before):
                keepme.write_text(before)
                result = self.update("--homebrew-v2", "--keep-options", TM_BREW_REINSTALL_FAIL="1")
                self.assertIn("restored the previous launcher", result.stderr)
                self.assertEqual(keepme.read_text(), after)
        result = self.update("--homebrew-v2", "--keep-options")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(keepme.read_text(), after)

    def test_selected_scene_refuses_an_unusable_keepme_before_any_change(self):
        self.prepare_selected_upgrade()
        keepme, target = self.old_keg / ".keepme", self.base / "elsewhere"
        target.write_text("do not touch\n")

        def read_only():
            keepme.write_text("/another/checkout\n")
            keepme.chmod(0o444)

        cases = {
            "directory": keepme.mkdir,
            "link": lambda: keepme.symlink_to(target),
            "dangling link": lambda: keepme.symlink_to(self.base / "missing"),
            "fifo": lambda: os.mkfifo(keepme),
            "NUL byte": lambda: keepme.write_bytes(b"/another/checkout\0\n"),
            "not UTF-8": lambda: keepme.write_bytes(b"/another/\xff\n"),
        }
        if os.geteuid():
            cases["read-only"] = read_only
        for name, create in cases.items():
            with self.subTest(name):
                create()
                before = keepme.lstat()[:9:8]  # mode and modification time
                result = self.update("--homebrew-v2", "--keep-options")
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("could not be protected", result.stderr)
                self.assertEqual(keepme.lstat()[:9:8], before)
                self.assertEqual(target.read_text(), "do not touch\n")
                self.assertFalse((self.base / "missing").exists())
                self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), self.head)
                self.assertFalse((self.root / ".git/xplanet-update-recovery").exists())
                self.assert_scene_and_desktop_kept()
                self.assertFalse(any(call[0] == "upgrade" for call in self.brew_calls()))
                keepme.rmdir() if name == "directory" else keepme.unlink()

    def test_selected_scene_interrupted_after_verified_upgrade_asks_for_review(self):
        self.prepare_selected_upgrade()
        status, _, error = self.interrupt_rebuild(
            signal.SIGTERM, launcher_only=True, arguments=("--homebrew-v2", "--keep-options"))
        self.assertEqual(status, 143, error)
        self.assertIn("Review and apply the selected scene again", error)
        self.assert_scene_and_desktop_kept()
        self.assertTrue((self.old_keg / ".keepme").is_file())

    def test_selected_scene_upgrade_reports_a_damaged_old_keg(self):
        self.prepare_selected_upgrade()
        result = self.update("--homebrew-v2", "--keep-options", TM_BREW_BREAK_OLD_KEG="1")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("changed or no longer runs", result.stderr)
        self.assertEqual(json.loads(self.running.read_text()), ["101"])
        self.assertFalse(self.events.exists())

    def test_selected_scene_refuses_a_rebuild_that_would_replace_its_keg(self):
        self.prepare_selected_upgrade()
        base = json.loads(self.environment["TM_FORMULA_INFO"])["formulae"][0]
        for changes, reason in (
            ({"versions": {"stable": "2.2.4"}, "outdated": False}, "without a newer version"),
            ({"versions": {"stable": "2.2.3"}, "outdated": False}, "without a newer version"),
            ({"versions": {}}, "did not report the available version"),
            ({"versions": {"stable": "../2.2.5"}}, "did not report the available version"),
            (None, "already in the Homebrew Cellar"),
        ):
            with self.subTest(changes=changes):
                if changes is None:
                    self.new_keg.mkdir()
                info = json.dumps({"formulae": [{**base, **(changes or {})}]})
                result = self.update("--homebrew-v2", "--keep-options", TM_FORMULA_INFO=info)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("a TOML Configurator scene is selected", result.stderr)
                self.assertIn(reason, result.stderr)
                self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), self.head)
                self.assert_scene_and_desktop_kept()
                self.assertFalse(any(call[0] == "upgrade" for call in self.brew_calls()))

    def test_managed_v2_interrupted_reinstall_recovers_only_selected_keg(self):
        self.prepare_managed_v2()
        original = self.git(self.root, "rev-parse", "HEAD")
        self.change_formula()
        self.publish("new.txt", "upstream\n")
        status, _, error = self.interrupt_rebuild(
            signal.SIGTERM, arguments=("--homebrew-v2", "--keep-options"))
        self.assertEqual(status, 143, error)
        self.assertIn("restored the previous launcher", error)
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), original)
        self.assertFalse(any("blogabe/xplanet/xplanet" in args for args in self.brew_calls()))

    def test_managed_v2_failed_reinstall_recovers_its_original_keg(self):
        self.prepare_managed_v2()
        original = self.git(self.root, "rev-parse", "HEAD")
        self.change_formula()
        self.publish("new.txt", "upstream\n")
        result = self.update("--homebrew-v2", "--keep-options", TM_BREW_REINSTALL_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("restored the previous launcher", result.stderr)
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), original)
        prefix_query = ["--prefix", "--installed", "blogabe/xplanet/xplanet2"]
        self.assertGreaterEqual(self.brew_calls().count(prefix_query), 2)
        self.assertFalse(any("blogabe/xplanet/xplanet" in args for args in self.brew_calls()))

    def test_bound_v2_failed_reinstall_preserves_renderer_and_running_display(self):
        self.prepare_managed_v2()
        binding = self.root / ".state/xplanet/renderer.path"
        binding.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        binding.write_text(str(self.prefix / "bin/xplanet2") + "\n")
        binding.chmod(0o600)
        package = [binding, self.receipt, self.prefix / "libexec/bin/xplanet2",
                   self.prefix / "libexec/bin/xplanet-desktop"]
        original_package = [path.read_bytes() for path in package]
        original_head = self.git(self.root, "rev-parse", "HEAD")
        self.running.write_text(json.dumps(["101"]))
        launchctl_trace = self.base / "launchctl.trace"
        self.change_formula()
        self.publish("new.txt", "upstream\n")

        result = self.update("--keep-options", TM_BREW_REINSTALL_FAIL="1",
                             MOCK_LAUNCHCTL_TRACE=str(launchctl_trace))
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("restored the previous launcher", result.stderr)
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), original_head)
        self.assertFalse((self.root / "new.txt").exists())
        self.assertEqual([path.read_bytes() for path in package], original_package)
        self.assertEqual(json.loads(self.running.read_text()), ["101"])
        self.assertFalse(self.events.exists())
        if launchctl_trace.exists():
            self.assertFalse(any(line.startswith(("bootout ", "bootstrap ", "kickstart "))
                                 for line in launchctl_trace.read_text().splitlines()))
        self.assertEqual([call for call in self.brew_calls() if call[0] == "reinstall"],
                         [["reinstall", "--formula", "--build-from-source",
                           "blogabe/xplanet/xplanet2"]])

    def test_fast_forwards_configured_upstream_only(self):
        selection = self.root / "config/totalmarker.python"
        selection.write_text("/chosen/provider/python3\n")
        with (self.root / ".git/info/exclude").open("a") as exclusions:
            exclusions.write("config/totalmarker.python\n")
        original_selection = selection.read_bytes()
        self.publish("new.txt", "upstream\n")
        target = self.git(self.publisher, "rev-parse", "HEAD")
        hook = self.root / ".git/hooks/post-merge"
        sentinel = self.base / "unexpected-hook"
        hook.write_text(f'#!/bin/sh\ntouch "{sentinel}"\n')
        hook.chmod(0o755)
        result = self.update()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Checking the configured Git upstream", result.stdout)
        self.assertIn("Checking the blogabe/xplanet Homebrew formula", result.stdout)
        self.assertIn("formula unchanged", result.stdout)
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), target)
        self.assertEqual(self.git(self.root, "rev-parse", "@{upstream}"), target)
        self.assertEqual(self.git(self.root, "rev-list", "--left-right", "--count", "HEAD...@{upstream}"), "0\t0")
        self.assertEqual((self.root / "new.txt").read_text(), "upstream\n")
        self.assertFalse(sentinel.exists())
        self.assertEqual(selection.read_bytes(), original_selection)

    def test_fetch_updates_custom_upstream_mapping_only(self):
        original = self.git(self.root, "rev-parse", "refs/remotes/origin/main")
        self.git(self.root, "config", "remote.origin.fetch",
                 "+refs/heads/*:refs/remotes/origin/custom/*")
        self.publish("new.txt", "upstream\n")
        target = self.git(self.publisher, "rev-parse", "HEAD")
        result = self.update()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), target)
        self.assertEqual(self.git(self.root, "rev-parse", "@{upstream}"), target)
        self.assertEqual(self.git(self.root, "rev-parse", "refs/remotes/origin/main"), original)

    def test_dirty_tracked_worktree_refuses_before_fetch(self):
        self.publish("new.txt", "upstream\n")
        old_head = self.git(self.root, "rev-parse", "HEAD")
        old_upstream = self.git(self.root, "rev-parse", "@{upstream}")
        (self.root / "tracked.txt").write_text("my edits\n")
        result = self.update()
        self.assertEqual(result.returncode, 2)
        self.assertIn("local tracked changes", result.stderr)
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), old_head)
        self.assertEqual(self.git(self.root, "rev-parse", "@{upstream}"), old_upstream)
        self.assertEqual((self.root / "tracked.txt").read_text(), "my edits\n")

    def test_untracked_and_ignored_collisions_are_preserved(self):
        for name in ("new.txt", "cache/report.txt"):
            with self.subTest(name=name):
                self.publish(name, "upstream\n")
                local = self.root / name
                local.parent.mkdir(parents=True, exist_ok=True)
                local.write_text("mine\n")
                old_head = self.git(self.root, "rev-parse", "HEAD")
                result = self.update()
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), old_head)
                self.assertEqual(local.read_text(), "mine\n")
                local.unlink()

    def test_divergence_does_not_merge_or_reset(self):
        self.publish("new.txt", "upstream\n")
        (self.root / "local.txt").write_text("local\n")
        self.git(self.root, "add", "local.txt")
        self.git(self.root, "commit", "-m", "local")
        local_head = self.git(self.root, "rev-parse", "HEAD")
        result = self.update()
        self.assertEqual(result.returncode, 2)
        self.assertIn("fast-forward", result.stderr)
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), local_head)

    def test_missing_upstream_refuses_without_fetch(self):
        self.publish("unfetched.txt", "upstream\n")
        before = self.git(self.root, "rev-parse", "origin/main")
        self.git(self.root, "branch", "--unset-upstream")
        result = self.update()
        self.assertEqual(result.returncode, 2)
        self.assertIn("configured upstream", result.stderr)
        self.assertEqual(self.git(self.root, "rev-parse", "origin/main"), before)
        self.assertFalse((self.root / "unfetched.txt").exists())
        self.assertEqual(self.brew_calls(), [])

    def test_branch_switch_during_fetch_cannot_advance_other_branch(self):
        original = self.git(self.root, "rev-parse", "HEAD")
        self.git(self.root, "branch", "other")
        self.publish("new.txt", "upstream\n")
        wrapper_dir = self.base / "git-wrapper"
        wrapper_dir.mkdir()
        wrapper = wrapper_dir / "git"
        wrapper.write_text(
            '#!/bin/sh\n'
            'if [ "$3" = fetch ]; then\n'
            '    "$TM_REAL_GIT" "$@" || exit $?\n'
            '    "$TM_REAL_GIT" -C "$TM_ROOT" switch other >/dev/null || exit $?\n'
            '    exit 0\n'
            'fi\n'
            'exec "$TM_REAL_GIT" "$@"\n')
        wrapper.chmod(0o755)
        result = self.update(
            PATH=f"{wrapper_dir}:{self.environment['PATH']}",
            TM_REAL_GIT=shutil.which("git"), TM_ROOT=str(self.root))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("checkout changed during fetch", result.stderr)
        self.assertEqual(self.git(self.root, "branch", "--show-current"), "other")
        self.assertEqual(self.git(self.root, "rev-parse", "main"), original)
        self.assertEqual(self.git(self.root, "rev-parse", "other"), original)
        self.assertFalse((self.root / "new.txt").exists())

    def test_commit_change_during_fetch_is_reported(self):
        self.publish("new.txt", "upstream\n")
        target = self.git(self.publisher, "rev-parse", "HEAD")
        wrapper_dir = self.base / "git-wrapper"
        wrapper_dir.mkdir()
        wrapper = wrapper_dir / "git"
        wrapper.write_text(
            '#!/bin/sh\n'
            'if [ "$3" = fetch ]; then\n'
            '    "$TM_REAL_GIT" "$@" || exit $?\n'
            '    "$TM_REAL_GIT" -C "$TM_ROOT" -c core.hooksPath=/dev/null '
            'merge --ff-only FETCH_HEAD >/dev/null || exit $?\n'
            '    exit 0\n'
            'fi\n'
            'exec "$TM_REAL_GIT" "$@"\n')
        wrapper.chmod(0o755)
        result = self.update(
            PATH=f"{wrapper_dir}:{self.environment['PATH']}",
            TM_REAL_GIT=shutil.which("git"), TM_ROOT=str(self.root))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("checkout changed during fetch", result.stderr)
        self.assertEqual(self.git(self.root, "branch", "--show-current"), "main")
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), target)
        self.assertEqual(self.git(self.root, "rev-parse", "@{upstream}"), target)
        self.assertEqual(self.git(self.root, "rev-list", "--left-right", "--count", "HEAD...@{upstream}"), "0\t0")

    def test_upstream_change_during_fetch_is_reported(self):
        self.publish("new.txt", "upstream\n")
        original = self.git(self.root, "rev-parse", "HEAD")
        wrapper_dir = self.base / "git-wrapper"
        wrapper_dir.mkdir()
        wrapper = wrapper_dir / "git"
        wrapper.write_text(
            '#!/bin/sh\n'
            'if [ "$3" = fetch ]; then\n'
            '    "$TM_REAL_GIT" "$@" || exit $?\n'
            '    "$TM_REAL_GIT" -C "$TM_ROOT" config branch.main.merge '
            'refs/heads/other || exit $?\n'
            '    exit 0\n'
            'fi\n'
            'exec "$TM_REAL_GIT" "$@"\n')
        wrapper.chmod(0o755)
        result = self.update(
            PATH=f"{wrapper_dir}:{self.environment['PATH']}",
            TM_REAL_GIT=shutil.which("git"), TM_ROOT=str(self.root))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("upstream changed during fetch", result.stderr)
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), original)
        self.assertFalse((self.root / "new.txt").exists())

    def test_unrelated_tap_commit_does_not_reinstall(self):
        (self.tap / "README.md").write_text("unrelated\n")
        self.git(self.tap, "add", "README.md")
        self.git(self.tap, "commit", "-m", "tap documentation")
        result = self.update()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("formula unchanged", result.stdout)
        self.assertEqual(self.brew_calls(), [["update"], ["--repository", "blogabe/xplanet"],
                         ["--prefix", "--installed", "blogabe/xplanet/xplanet"],
                         ["formula", "blogabe/xplanet/xplanet"],
                         ["info", "--json=v2", "--formula", "blogabe/xplanet/xplanet"]])

    def test_same_revision_formula_change_reinstalls_once_with_installed_options(self):
        self.change_formula()
        original_options = json.loads(self.receipt.read_text())["used_options"]
        result = self.update()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("formula changed; rebuilding from source", result.stdout)
        self.assertIn("build options verified", result.stdout)
        calls = self.brew_calls()
        self.assertEqual(calls[-1], ["--prefix", "--installed", "blogabe/xplanet/xplanet"])
        rebuild = next(call for call in calls if call[0] == "reinstall")
        self.assertEqual(rebuild[:4], ["reinstall", "--formula", "--build-from-source",
                                      "blogabe/xplanet/xplanet"])
        self.assertCountEqual(rebuild[4:], original_options)
        self.assertEqual(json.loads(self.receipt.read_text())["source"]["tap_git_head"],
                         self.git(self.tap, "rev-parse", "HEAD"))
        second = self.update()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(self.events.read_text().splitlines(), ["reinstall"])
        self.assertEqual(sum(call[0] == "reinstall" for call in self.brew_calls()), 1)

    def test_formula_change_restart_stops_all_current_user_instances(self):
        self.change_formula()
        self.running.write_text(json.dumps(["101", "202"]))
        result = self.update()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.events.read_text().splitlines(),
                         ["reinstall", "TERM 101", "TERM 202", "start"])
        self.assertEqual(json.loads(self.running.read_text()), [])
        self.assertIn("Restarting the running Xplanet display", result.stdout)

    def test_verified_reinstall_reports_restart_failure(self):
        self.change_formula()
        self.running.write_text(json.dumps(["101"]))
        result = self.update(MOCK_KICKSTART_FAIL="1")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("reinstalled, but the display could not be restarted", result.stderr)
        self.assertEqual(sum(call[0] == "reinstall" for call in self.brew_calls()), 1)
        self.assertNotIn("start", self.events.read_text().splitlines())


    def test_formula_rebuild_with_current_user_renderer_restarts(self):
        self.change_formula()
        self.running.write_text(json.dumps(["202"]))
        result = self.update()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.events.read_text().splitlines(), ["reinstall", "TERM 202", "start"])
        self.assertEqual(json.loads(self.running.read_text()), [])

    def interrupt_rebuild(self, signum, while_running=None, launcher_only=False, after_interrupt=None, arguments=()):
        ready = self.base / "rebuilding"
        resume = self.base / "finish-rebuild"
        overrides = {"TM_BREW_REBUILD_RESUME": str(resume)} if launcher_only else {}
        process = subprocess.Popen(
            [str(self.launcher), "update", *arguments], cwd=self.base,
            env={**self.environment, "TM_BREW_REBUILD_READY": str(ready), **overrides},
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=True,
        )
        try:
            deadline = time.monotonic() + 10
            while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.01)
            if not ready.exists() and process.poll() is not None:
                self.fail(str(process.communicate()))
            self.assertTrue(ready.exists())
            if while_running is not None:
                while_running()
            if launcher_only:
                os.kill(process.pid, signum)
                resume.touch()
            else:
                os.killpg(process.pid, signum)
            if after_interrupt is not None:
                after_interrupt(process)
            stdout, stderr = process.communicate(timeout=10)
            return process.returncode, stdout, stderr
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate()

    def assert_signal_rolls_back(self, signum):
        self.change_formula()
        before = self.git(self.root, "rev-parse", "HEAD")
        self.publish("upstream.txt", "advanced\n")
        self.running.write_text(json.dumps(["101"]))
        status, _, error = self.interrupt_rebuild(signum)
        self.assertEqual(status, 128 + signum, error)
        self.assertIn("restored the previous launcher", error)
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), before)
        self.assertFalse(self.events.exists())
        self.assertFalse((self.root / ".git/xplanet-update-recovery").exists())
        retry = self.update()
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertIn("Previous Xplanet update: Interrupted", retry.stdout)

    def test_interrupt_rolls_back_after_ctrl_c(self):
        self.assert_signal_rolls_back(signal.SIGINT)

    def test_interrupt_rolls_back_after_hangup(self):
        self.assert_signal_rolls_back(signal.SIGHUP)

    def test_interrupt_rolls_back_after_term(self):
        self.assert_signal_rolls_back(signal.SIGTERM)

    def prepare_rollback_git_wrapper(self, *, phase, partial_failure=False):
        self.checkout_ready = self.base / "rollback-git-ready"
        self.checkout_resume = self.base / "rollback-git-resume"
        self.environment.update({
            "TM_REAL_GIT": shutil.which("git"),
            "TM_ROLLBACK_READY": str(self.checkout_ready),
            "TM_ROLLBACK_RESUME": str(self.checkout_resume),
            "TM_ROLLBACK_PHASE": phase,
            "TM_ROLLBACK_PARTIAL": "yes" if partial_failure else "",
        })
        fake_git = self.fake_bin / "git"
        fake_git.write_text("#!" + sys.executable + "\n" + r"""
import os
from pathlib import Path
import subprocess
import sys
import time

args = sys.argv[1:]
root = os.environ["TM_UPDATE_ROOT"]
phase = os.environ["TM_ROLLBACK_PHASE"]
is_checkout = "checkout" in args and "--no-overwrite-ignore" in args
is_status = "status" in args
is_rollback = (
    len(args) > 2 and args[:2] == ["-C", root]
    and (is_checkout or (phase == "status" and is_status))
    and (Path(root) / ".git/xplanet-update-recovery").exists()
    and (Path(root) / "tracked.txt").read_text() == "updated\n"
)
git = os.environ["TM_REAL_GIT"]
if is_rollback and (is_checkout if phase == "checkout" else is_status):
    if os.environ["TM_ROLLBACK_PARTIAL"] == "yes":
        # Simulate Git exiting after changing the working files, without
        # changing HEAD or the index. The recovery path must never force a reset.
        subprocess.run(
            [git, "-C", root, "restore", "--source=" + args[-1], "--worktree", "--", "tracked.txt"],
            check=True,
        )
        sys.exit(128)
    Path(os.environ["TM_ROLLBACK_READY"]).write_text(str(os.getpgrp()))
    end = time.monotonic() + 10
    while not Path(os.environ["TM_ROLLBACK_RESUME"]).exists():
        if time.monotonic() > end:
            sys.exit(124)
        time.sleep(0.01)
os.execv(git, [git, *args])
""")
        fake_git.chmod(0o700)

    def assert_repeat_signal_recovers(self, signum, phase):
        self.change_formula()
        before = self.git(self.root, "rev-parse", "HEAD")
        self.publish("tracked.txt", "updated\n")
        self.prepare_rollback_git_wrapper(phase=phase)

        def interrupt_worker(process):
            deadline = time.monotonic() + 10
            try:
                while not self.checkout_ready.exists() and process.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(self.checkout_ready.exists(), "rollback Git did not start")
                self.assertNotEqual(int(self.checkout_ready.read_text()), process.pid)
                os.killpg(process.pid, signum)
            finally:
                self.checkout_resume.touch()

        code, _, error = self.interrupt_rebuild(signum, after_interrupt=interrupt_worker)
        self.assertEqual(code, 128 + signum, error)
        self.assertIn("restored the previous launcher", error)
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), before)
        self.assertEqual(self.git(self.root, "status", "--porcelain", "--untracked-files=no"), "")
        self.assertEqual((self.root / "tracked.txt").read_text(), "original\n")
        self.assertFalse((self.root / ".git/xplanet-update-recovery").exists())

    def test_repeat_ctrl_c_during_rollback_checkout(self):
        self.assert_repeat_signal_recovers(signal.SIGINT, "checkout")

    def test_repeat_term_during_rollback_checkout(self):
        self.assert_repeat_signal_recovers(signal.SIGTERM, "checkout")

    def test_repeat_hangup_during_rollback_check(self):
        self.assert_repeat_signal_recovers(signal.SIGHUP, "status")

    def test_incomplete_rollback_reports_uncertainty_and_preserves_tree(self):
        self.change_formula()
        self.publish("tracked.txt", "updated\n")
        target = self.git(self.publisher, "rev-parse", "HEAD")
        self.prepare_rollback_git_wrapper(phase="checkout", partial_failure=True)
        code, _, error = self.interrupt_rebuild(signal.SIGINT)
        self.assertEqual(code, 130, error)
        self.assertIn("launcher rollback could not be confirmed", error)
        self.assertNotIn("no rollback was performed", error)
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), target)
        self.assertEqual(self.git(self.root, "show", ":tracked.txt"), "updated")
        self.assertEqual((self.root / "tracked.txt").read_text(), "original\n")
        record = self.root / ".git/xplanet-update-recovery"
        self.assertTrue(record.is_file())
        retry = self.update()
        self.assertEqual(retry.returncode, 2, retry.stderr)
        self.assertIn("an update recovery record remains", retry.stderr)
        self.assertTrue(record.is_file())
        self.assertEqual((self.root / "tracked.txt").read_text(), "original\n")

    def test_launcher_only_term_allows_verified_rebuild_without_restart(self):
        self.change_formula()
        self.publish("upstream.txt", "advanced\n")
        self.running.write_text(json.dumps(["101"]))
        target = self.git(self.publisher, "rev-parse", "HEAD")
        status, _, error = self.interrupt_rebuild(signal.SIGTERM, launcher_only=True)
        self.assertEqual(status, 143, error)
        self.assertIn("the rebuilt renderer was verified", error)
        self.assertIn("Run xplanet.sh restart", error)
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), target)
        self.assertEqual(self.events.read_text().splitlines(), ["reinstall"])
        self.assertFalse((self.root / ".git/xplanet-update-recovery").exists())

    def test_interrupt_does_not_rollback_modified_package_or_start_display(self):
        self.change_formula()
        self.publish("upstream.txt", "advanced\n")
        self.running.write_text(json.dumps(["101"]))
        status, _, error = self.interrupt_rebuild(
            signal.SIGTERM, lambda: (self.prefix / "bin/xplanet").unlink(),
        )
        self.assertEqual(status, 143, error)
        self.assertIn("no rollback was performed", error)
        self.assertTrue((self.root / "upstream.txt").is_file())
        self.assertTrue((self.root / ".git/xplanet-update-recovery").is_file())
        self.assertFalse(self.events.exists())

    def test_overlapping_update_is_blocked_until_interruption_is_handled(self):
        self.change_formula()
        self.publish("upstream.txt", "advanced\n")
        def overlapping_update():
            before = self.brew_calls()
            result = self.update()
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("another update is running", result.stderr)
            self.assertEqual(self.brew_calls(), before)
        status, _, error = self.interrupt_rebuild(signal.SIGTERM, overlapping_update)
        self.assertEqual(status, 143, error)
        self.assertIn("restored the previous launcher", error)

    def test_failed_retry_after_uncatchable_interrupt_uses_original_rollback(self):
        self.change_formula()
        before = self.git(self.root, "rev-parse", "HEAD")
        self.publish("upstream.txt", "advanced\n")
        status, _, error = self.interrupt_rebuild(signal.SIGKILL)
        self.assertEqual(status, -signal.SIGKILL, error)
        self.assertTrue((self.root / "upstream.txt").is_file())
        self.assertTrue((self.root / ".git/xplanet-update-recovery").is_file())
        self.publish("newer.txt", "newer\n")
        retry = self.update(TM_BREW_REINSTALL_FAIL="1")
        self.assertEqual(retry.returncode, 2, retry.stderr)
        self.assertIn("restored the previous launcher", retry.stderr)
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), before)
        self.assertFalse((self.root / "newer.txt").exists())

    def test_successful_retry_finishes_previous_target_before_newer_upstream(self):
        self.change_formula()
        self.publish("upstream.txt", "advanced\n")
        target = self.git(self.publisher, "rev-parse", "HEAD")
        status, _, error = self.interrupt_rebuild(signal.SIGKILL)
        self.assertEqual(status, -signal.SIGKILL, error)
        self.publish("newer.txt", "newer\n")
        retry = self.update()
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), target)
        self.assertFalse((self.root / "newer.txt").exists())
        next_update = self.update()
        self.assertEqual(next_update.returncode, 0, next_update.stderr)
        self.assertTrue((self.root / "newer.txt").exists())

    def test_unwritable_recovery_record_refuses_advance_and_rebuild(self):
        self.change_formula()
        self.publish("upstream.txt", "advanced\n")
        before = self.git(self.root, "rev-parse", "HEAD")
        mock = self.fake_bin / "mktemp"
        mock.write_text('#!/bin/sh\ncase "$1" in */.xplanet-update.*) exit 1;; esac\n'
                        'exec /usr/bin/mktemp "$@"\n')
        mock.chmod(0o755)
        result = self.update()
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("could not save the launcher rollback point", result.stderr)
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), before)
        self.assertFalse(any(call[0] == "reinstall" for call in self.brew_calls()))

    def test_failed_reinstall_leaves_running_display_untouched(self):
        self.change_formula()
        self.running.write_text(json.dumps(["101"]))
        result = self.update(TM_BREW_REINSTALL_FAIL="1")
        self.assertEqual(result.returncode, 2)
        self.assertIn("formula reinstall failed", result.stderr)
        self.assertTrue(any(call[0] == "reinstall" for call in self.brew_calls()))
        self.assertEqual(json.loads(self.running.read_text()), ["101"])
        self.assertFalse(self.events.exists())

    def test_failed_reinstall_restores_launcher_if_old_package_is_intact(self):
        self.change_formula()
        before = self.git(self.root, "rev-parse", "HEAD")
        self.publish("upstream.txt", "advanced\n")
        (self.root / "local.txt").write_text("keep\n")
        result = self.update(TM_BREW_REINSTALL_FAIL="1")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("restored the previous launcher", result.stderr)
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), before)
        self.assertEqual((self.root / "local.txt").read_text(), "keep\n")
        self.assertFalse((self.root / "upstream.txt").exists())

    def test_failed_reinstall_with_missing_renderer_leaves_checkout_in_place(self):
        self.change_formula()
        self.publish("upstream.txt", "advanced\n")
        result = self.update(TM_BREW_REINSTALL_FAIL="1", TM_BREW_REMOVE_RENDERER="1")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("no rollback was performed", result.stderr)
        self.assertEqual((self.root / "upstream.txt").read_text(), "advanced\n")

    def test_failed_reinstall_preserves_concurrent_local_edit(self):
        self.change_formula()
        self.publish("upstream.txt", "advanced\n")
        result = self.update(TM_BREW_REINSTALL_FAIL="1", TM_BREW_EDIT_CHECKOUT="1")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("no rollback was performed", result.stderr)
        self.assertEqual((self.root / "tracked.txt").read_text(), "local edit\n")
        self.assertEqual((self.root / "upstream.txt").read_text(), "advanced\n")

    def test_process_inspection_failure_prevents_reinstall(self):
        self.change_formula()
        result = self.update(TM_PGREP_FAIL="1")
        self.assertEqual(result.returncode, 2)
        self.assertIn("could not inspect", result.stderr)
        self.assertFalse(any(call[0] == "reinstall" for call in self.brew_calls()))
        self.assertFalse(self.events.exists())

    def test_missing_provenance_refuses_unknown_rebuild(self):
        self.change_formula()
        data = json.loads(self.receipt.read_text())
        del data["source"]["tap_git_head"]
        self.receipt.write_text(json.dumps(data))
        result = self.update()
        self.assertEqual(result.returncode, 2)
        self.assertIn("tap commit", result.stderr)
        self.assertFalse(any(call[0] == "reinstall" for call in self.brew_calls()))

    def test_other_tap_or_missing_receipt_does_not_switch_formula(self):
        self.change_formula()
        self.write_receipt(self.git(self.tap, "rev-parse", "HEAD~1"),
                           tap="homebrew/core")
        wrong = self.update()
        self.assertEqual(wrong.returncode, 2)
        self.assertIn("refusing to switch formula", wrong.stderr)
        self.receipt.unlink()
        missing = self.update()
        self.assertEqual(missing.returncode, 2)
        self.assertIn("no Homebrew receipt", missing.stderr)
        self.assertFalse(any(call[0] == "reinstall" for call in self.brew_calls()))

    def test_failed_tap_update_and_reinstall_report_distinctly(self):
        self.change_formula()
        update_failed = self.update(TM_BREW_UPDATE_EXIT="37")
        self.assertEqual(update_failed.returncode, 2)
        self.assertIn("could not update its taps", update_failed.stderr)
        self.assertFalse(any(call[0] == "reinstall" for call in self.brew_calls()))
        reinstall_failed = self.update(TM_BREW_REINSTALL_FAIL="1")
        self.assertEqual(reinstall_failed.returncode, 2)
        self.assertIn("reinstall failed", reinstall_failed.stderr)
        self.assertNotEqual(
            json.loads(self.receipt.read_text())["source"]["tap_git_head"],
            self.git(self.tap, "rev-parse", "HEAD"))

    def test_missing_brew_prevents_git_fast_forward(self):
        self.publish("new.txt", "upstream\n")
        old_head = self.git(self.root, "rev-parse", "HEAD")
        brew = self.fake_bin / "brew"
        brew.rename(self.fake_bin / "brew-hidden")
        result = self.update()
        self.assertEqual(result.returncode, 2)
        self.assertIn("Homebrew is unavailable", result.stderr)
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), old_head)
        self.assertFalse((self.root / "new.txt").exists())

    def test_missing_tap_or_local_formula_edit_refuses_reinstall(self):
        self.change_formula()
        missing_tap = self.update(TM_BREW_TAP_MISSING="1")
        self.assertEqual(missing_tap.returncode, 2)
        self.assertIn("tap is unavailable", missing_tap.stderr)
        self.formula.write_text(self.formula.read_text() + "# local edit\\n")
        dirty = self.update()
        self.assertEqual(dirty.returncode, 2)
        self.assertIn("local changes", dirty.stderr)
        self.assertFalse(any(call[0] == "reinstall" for call in self.brew_calls()))

    def test_unrecognized_installed_option_is_not_silently_dropped(self):
        self.change_formula()
        self.write_receipt(self.git(self.tap, "rev-parse", "HEAD~1"),
                           options=("--with-cspice", "--custom-option"))
        result = self.update()
        self.assertEqual(result.returncode, 2)
        self.assertIn("unsupported build option", result.stderr)
        self.assertFalse(any(call[0] == "reinstall" for call in self.brew_calls()))

    def test_changed_options_after_rebuild_are_not_reported_as_success_or_restarted(self):
        self.change_formula()
        self.running.write_text(json.dumps(["101"]))
        result = self.update(TM_BREW_LOSE_OPTIONS="1")
        self.assertEqual(result.returncode, 2)
        self.assertIn("different build options", result.stderr)
        self.assertEqual(json.loads(self.running.read_text()), ["101"])
        self.assertEqual(self.events.read_text().splitlines(), ["reinstall"])

    def test_formula_preflight_leaves_launcher_and_renderer_unchanged(self):
        self.change_formula()
        self.publish("advanced.txt", "new\n")
        old_head = self.git(self.root, "rev-parse", "HEAD")
        receipt = self.receipt.read_bytes()
        for changes, message in (
            ({"pinned": True}, "pinned in Homebrew"),
            ({"disabled": True}, "disabled in Homebrew"),
            ({"requirements": [{"name": "macos", "version": "99.0", "specs": ["stable"]}]},
             "requires macOS 99.0"),
        ):
            with self.subTest(changes=changes):
                metadata = json.loads(FORMULA_JSON)
                metadata["formulae"][0].update(changes)
                result = self.update(TM_FORMULA_INFO=json.dumps(metadata))
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn(message, result.stderr)
                self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), old_head)
                self.assertEqual(self.receipt.read_bytes(), receipt)
                self.assertFalse(any(call[0] == "reinstall" for call in self.brew_calls()))

    def test_old_selection_is_refused_before_any_change(self):
        selector = self.root / "config/desktop.scene"
        self.publish("advanced.txt", "new\n")
        self.running.write_text(json.dumps(["101"]))

        def state():
            return {str(path): (path.lstat().st_mode, path.lstat().st_mtime_ns,
                                os.readlink(path) if path.is_symlink()
                                else path.read_bytes() if path.is_file() else None)
                    for top in (self.root, self.tap, self.prefix) for path in top.rglob("*")}

        for formula in ("unchanged", "changed"):
            if formula == "changed":
                self.change_formula()
            for kind in ("file", "link", "broken link"):
                with self.subTest(formula=formula, kind=kind):
                    if kind == "file":
                        selector.write_text("old\n")
                    else:
                        selector.symlink_to("../tracked.txt" if kind == "link" else "missing")
                    before = state()
                    result = self.update()
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    self.assertIn("config/desktop.scene selects an Xplanet 1.x scene", result.stderr)
                    self.assertEqual(state(), before)
                    self.assertEqual(self.brew_calls(), [])
                    self.assertFalse(self.events.exists())
                    selector.unlink()

            with self.subTest(formula=formula, kind="added during the update"):
                head = self.git(self.root, "rev-parse", "HEAD")
                receipt = self.receipt.read_bytes()
                result = self.update(TM_BREW_ADDS_SELECTION=str(selector))
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("config/desktop.scene selects an Xplanet 1.x scene", result.stderr)
                self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), head)
                self.assertEqual(self.receipt.read_bytes(), receipt)
                self.assertFalse(any(call[0] == "reinstall" for call in self.brew_calls()))
                self.assertFalse(self.events.exists())
                selector.unlink()
                self.trace.unlink()

    def test_rebuild_does_not_replace_package_when_scene_is_selected(self):
        self.change_formula()
        self.publish("advanced.txt", "new\n")
        old_head = self.git(self.root, "rev-parse", "HEAD")
        self.running.write_text(json.dumps(["101"]))
        receipt = self.receipt.read_bytes()
        selected = "v1 " + "a" * 64 + "\n"
        for name, message in (
            ("desktop-v2.scene", "a TOML Configurator scene is selected"),
            ("desktop.scene", "config/desktop.scene selects an Xplanet 1.x scene"),
        ):
            with self.subTest(name=name):
                selector = self.root / "config" / name
                selector.write_text(selected)
                result = self.update()
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn(message, result.stderr)
                self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), old_head)
                self.assertEqual(selector.read_text(), selected)
                self.assertEqual(self.receipt.read_bytes(), receipt)
                self.assertFalse(self.events.exists())
                self.assertFalse(any(call[0] == "reinstall" for call in self.brew_calls()))
                selector.unlink()

    def test_retired_png_option_migrates_only_when_png_is_mandatory(self):
        self.change_formula()
        self.publish("advanced.txt", "new\n")
        old_head = self.git(self.root, "rev-parse", "HEAD")
        self.write_receipt(self.git(self.tap, "rev-parse", "HEAD~1"),
                           options=("--without-libpng", "--without-giflib", "--with-cspice"))
        metadata = json.loads(FORMULA_JSON)
        formula = metadata["formulae"][0]
        formula["options"] = [option for option in formula["options"]
                              if option["option"] != "--without-libpng"]
        missing = self.update(TM_FORMULA_INFO=json.dumps(metadata))
        self.assertEqual(missing.returncode, 2, missing.stdout + missing.stderr)
        self.assertIn("no longer supported: --without-libpng", missing.stderr)
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), old_head)
        formula["dependencies"] = ["libpng"]
        result = self.update(TM_FORMULA_INFO=json.dumps(metadata))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("retires the old --without-libpng", result.stdout)
        reinstall = [call[4:] for call in self.brew_calls() if call[0] == "reinstall"]
        self.assertEqual(len(reinstall), 1)
        self.assertCountEqual(reinstall[0], ["--without-giflib", "--with-cspice"])
        self.assertCountEqual(json.loads(self.receipt.read_text())["used_options"], reinstall[0])
        self.assertEqual((self.root / "advanced.txt").read_text(), "new\n")

    def test_legacy_reduced_codec_receipt_migrates_without_asking_old_renderer_to_validate(self):
        self.change_formula()
        self.publish("advanced.txt", "new\n")
        self.write_receipt(self.git(self.tap, "rev-parse", "HEAD~1"),
                           options=("--without-giflib", "--without-libpng"))
        metadata = json.loads(FORMULA_JSON)
        formula = metadata["formulae"][0]
        formula["options"] = [option for option in formula["options"]
                              if option["option"] != "--without-libpng"]
        formula["dependencies"] = ["libpng"]
        package = self.prefix / "bin/xplanet"
        definition = self.root / "config/xp.def"
        definition.write_text(definition.read_text().replace(
            shlex.quote(str(self.mock_renderer)), shlex.quote(str(package))))
        package.write_text(
            "#!/bin/sh\ncase $1 in\n"
            "-version) printf '%s\\n' 'Xplanet 1.4.0' 'Compiled with support for:' "
            "'\tJPEG' '\tTIFF';;\n"
            "-validate) printf 'old validator called\\n' >> \"$TM_EVENT_TRACE\"; exit 1;;\n"
            "*) exit 99;;\nesac\n"
        )
        (self.prefix / "bin/xplanet-desktop").unlink()
        self.mock_renderer.write_text(
            "#!/bin/sh\ncase $1 in\n"
            "-version) printf '%s\\n' 'Xplanet 1.6.0' 'Compiled with support for:' "
            "'\tJPEG' '\tPNG' '\tTIFF' 'Frame pipe: 1';;\n"
            "-validate) printf '%s\\n' '{\"diagnostics\":[]}'; "
            "printf 'new validator called\\n' >> \"$TM_EVENT_TRACE\";;\n"
            "*) printf 'start\\n' >> \"$TM_EVENT_TRACE\";;\nesac\n"
        )
        self.running.write_text(json.dumps(["101"]))
        result = self.update(TM_FORMULA_INFO=json.dumps(metadata),
                             TM_BREW_REINSTALL_RENDERER=str(self.mock_renderer))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Legacy renderer: checking map formats with the rebuilt renderer", result.stdout)
        self.assertIn("retires the old --without-libpng", result.stdout)
        self.assertEqual(json.loads(self.receipt.read_text())["used_options"], ["--without-giflib"])
        self.assertEqual((self.root / "advanced.txt").read_text(), "new\n")
        events = self.events.read_text().splitlines()
        self.assertNotIn("old validator called", events)
        self.assertEqual(events[:3], ["reinstall", "new validator called", "TERM 101"])
        self.assertEqual(events[-1], "start")

    def test_reduced_codec_stock_map_blocks_rebuild_before_launcher_advances(self):
        self.change_formula()
        self.publish("advanced.txt", "new\n")
        old_head = self.git(self.root, "rev-parse", "HEAD")
        self.write_receipt(self.git(self.tap, "rev-parse", "HEAD~1"),
                           options=("--without-jpeg-turbo",))
        package = self.prefix / "bin/xplanet"
        definition = self.root / "config/xp.def"
        definition.write_text(definition.read_text().replace(
            shlex.quote(str(self.mock_renderer)), shlex.quote(str(package))))
        image = self.root / "earth.jpg"
        image.write_bytes(bytes.fromhex("ffd8ffe0"))
        report = json.dumps({"diagnostics": [
            {"code": "invalid_image", "field": "earth.map", "path": str(image)}
        ]})
        package.write_text(
            "#!/bin/sh\ncase $1 in\n"
            "-version) printf '%s\\n' 'Compiled with support for:' "
            "'\tGIF' '\tPNG' '\tTIFF' 'Frame pipe: 1';;\n"
            + "-validate) printf '%s\\n' " + shlex.quote(report) + "; exit 1;;\n"
            "*) exit 99;;\nesac\n"
        )
        result = self.update()
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("lacks JPEG support required by earth.map (earth.jpg)", result.stderr)
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), old_head)
        self.assertFalse(any(call[0] == "reinstall" for call in self.brew_calls()))
        self.assertFalse(self.events.exists())

    def test_launcher_does_not_advance_if_unchanged_tap_lacks_fileless_helper(self):
        self.publish("advanced.txt", "new\n")
        (self.prefix / "bin/xplanet-desktop").unlink()
        old_head = self.git(self.root, "rev-parse", "HEAD")
        result = self.update()
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("requires the packaged xplanet-desktop", result.stderr)
        self.assertEqual(self.git(self.root, "rev-parse", "HEAD"), old_head)
        self.assertFalse(any(call[0] == "reinstall" for call in self.brew_calls()))

    def test_update_rejects_option_changes_before_git_or_brew(self):
        for flag in ("--defaults", "--with-pango", "--without-giflib"):
            result = subprocess.run([str(self.launcher), "update", flag], cwd=self.base,
                                    env=self.environment, capture_output=True, text=True)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("preserves installed options", result.stderr)
            self.assertFalse(self.trace.exists())
            self.assertNotIn("Checking the configured Git upstream", result.stdout)
