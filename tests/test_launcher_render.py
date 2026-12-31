"""Launcher display and finite renders use fixture executables only."""
import json
from pathlib import Path
import os
import shlex
import sys
import shutil
import subprocess

from .support import (
    copy_launcher, Sandbox, stub_desktop_launchctl, write_presenter, write_renderer)
from .support_terminal import run_with_terminal_stdout


class LauncherRenderTests(Sandbox):
    def setUp(self):
        super().setUp()
        scripts = self.root / "scripts"
        scripts.mkdir()
        self.wrapper = scripts / "xplanet.sh"
        copy_launcher(self.wrapper, desktop=True)
        self.desktop_bin = self.base / 'desktop-bin'
        self.desktop_bin.mkdir()
        stub_desktop_launchctl(scripts, self.desktop_bin)
        pgrep = self.desktop_bin / 'pgrep'
        pgrep.write_text('#!/bin/sh\nexit 1\n')
        pgrep.chmod(0o700)
        self.capture = self.root / "output/preview/capture.json"
        self.mock = scripts / "xplanet2"
        write_renderer(self.mock)
        write_presenter(scripts / "xplanet-desktop")
        (self.root / "config").mkdir()
        self.scene = self.root / "config/xplanet.toml"
        self.scene.write_text("schema_version = 1\n")
        self.policy = self.root / "config/launcher.toml"
        self.environment = {"HOME": str(self.base), "ZDOTDIR": str(self.base), "PATH": f"{self.desktop_bin}:" + os.environ.get("PATH", "/usr/bin:/bin"),
                            "MOCK_CAPTURE": str(self.capture),
                            # Never discover a real package on the test host.
                            "XPLANET_V2_MANAGED_BIN": str(self.mock),
                            "PYTHONDONTWRITEBYTECODE": "1"}

    def invoke(self, command, extra_environment=None):
        environment = {**self.environment, **(extra_environment or {})}
        return subprocess.run([str(self.wrapper), command], cwd=self.base,
                              env=environment, capture_output=True, text=True,
                              check=False)

    def test_finite_render_uses_the_checkout_and_writes_only_under_output(self):
        for command, name in (("preview", "earth-manual.png"), ("render", "earth-render.png")):
            with self.subTest(command=command):
                result = self.invoke(command)
                self.assertEqual(result.returncode, 0, result.stderr)
                recorded = json.loads(self.capture.read_text())
                self.assertEqual(recorded["args"], [
                    "--frame-pipe", "scene", "--scene", str(self.scene),
                    "--project-root", str(self.root), "--live"])
                self.assertEqual(recorded["cwd"], str(self.root))
                self.assertEqual(recorded["tmp"], str(self.root / "output/preview/tmp"))
                self.assertEqual(recorded["cache"], str(self.root / "output/preview/cache"))
                self.assertEqual((self.root / "output/preview" / name).read_text(), "frame\n")
        self.assertFalse((self.root / ".state").exists())

    def test_fixed_clock_render_never_requires_the_python_runtime(self):
        clock = "2026-12-25T02:03:04Z"
        for command, name in (("preview", "earth-manual.png"), ("render", "earth-render.png")):
            with self.subTest(command=command):
                result = subprocess.run([str(self.wrapper), command, "--at", clock],
                    cwd=self.base, env={**self.environment,
                        "TOTALMARKER_PYTHON": str(self.base / "missing-python")},
                    capture_output=True, text=True, timeout=5)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
                self.assertEqual(json.loads(self.capture.read_text())["args"], [
                    "--frame-pipe", "scene", "--scene", str(self.scene),
                    "--project-root", str(self.root), "--at", clock])
                self.assertEqual((self.root / "output/preview" / name).read_text(), "frame\n")
        self.assertFalse((self.root / ".state").exists())

    def test_commands_without_a_configuration_refuse_and_never_read_xp_def(self):
        self.scene.unlink()
        # A file left from 1.6.2 was a shell script. It must not run.
        marker = self.base / "sourced"
        (self.root / "config/xp.def").write_text("touch " + shlex.quote(str(marker)) + "\n")
        trace = self.base / "launchctl.txt"
        for command in ("preview", "render", "start", "restart", "earth", "update"):
            with self.subTest(command=command):
                result = self.invoke(command, {"MOCK_LAUNCHCTL_TRACE": str(trace)})
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("no Xplanet 2 configuration in this checkout", result.stderr)
        self.assertFalse(marker.exists())
        self.assertFalse(self.capture.exists())
        self.assertFalse(trace.exists())

    def test_render_preserves_other_previews_exports_and_scenes(self):
        older=self.root/'dev/preview/old.png'
        older.parent.mkdir(parents=True)
        older.write_bytes(b'old preview')
        export=self.root/'output/exports/keep/preview.png'
        export.parent.mkdir(parents=True)
        export.write_bytes(b'user export')
        scene=self.root/'config/scenes/keep.toml'
        scene.parent.mkdir()
        scene.write_bytes(b'user scene')
        for command in ('preview','render'):
            result=self.invoke(command)
            self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(older.read_bytes(),b'old preview')
        self.assertEqual(export.read_bytes(),b'user export')
        self.assertEqual(scene.read_bytes(),b'user scene')

    def test_preview_refuses_linked_directories_and_output_files(self):
        outside=self.base/'outside'
        outside.mkdir()
        sentinel=outside/'keep'
        sentinel.write_bytes(b'outside')
        for relative in ('output','output/preview','output/preview/tmp','output/preview/cache','output/preview/earth-manual.png'):
            with self.subTest(relative=relative):
                target=self.root/relative
                target.parent.mkdir(parents=True,exist_ok=True)
                target.symlink_to(outside if relative.rsplit('/',1)[-1]!='earth-manual.png' else sentinel)
                result=self.invoke('preview')
                self.assertEqual(result.returncode,2,result.stderr)
                self.assertIn('symlink',result.stderr)
                self.assertFalse(self.capture.exists())
                self.assertEqual(list(outside.iterdir()),[sentinel])
                self.assertEqual(sentinel.read_bytes(),b'outside')
                target.unlink()
                if (self.root/'output').exists():
                    shutil.rmtree(self.root/'output')

    def test_preview_refuses_non_directory_parent_without_overwrite(self):
        target=self.root/'output'
        target.write_bytes(b'user file')
        result=self.invoke('preview')
        self.assertEqual(result.returncode,2,result.stderr)
        self.assertEqual(target.read_bytes(),b'user file')
        self.assertFalse(self.capture.exists())

    def test_preview_and_render_propagate_executable_exit_status(self):
        for command in ("preview", "render"):
            with self.subTest(command=command):
                self.capture.unlink(missing_ok=True)
                result = self.invoke(command, {"MOCK_EXIT": "37"})
                self.assertEqual(result.returncode, 37, result.stderr)
                self.assertTrue(self.capture.exists())

    def test_start_uses_foreground_flags_and_space_containing_paths(self):
        spaced = self.base / "project with spaces"
        self.root.rename(spaced)
        wrapper = spaced / "scripts/xplanet.sh"
        capture = self.base / "start-capture.json"
        environment = {**self.environment, "MOCK_CAPTURE": str(capture),
                       "XPLANET_V2_MANAGED_BIN": str(spaced / "scripts/xplanet2")}
        result = subprocess.run([str(wrapper), "start"], cwd=self.base,
                                env=environment, capture_output=True, text=True,
                                check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(
            (spaced / "logs/xplanet.log").read_text().splitlines(),
            ["Stock Xplanet maps selected; no monthly Earth link to change.",
             "Xplanet desktop session: launcher_commit=unknown renderer_version=2.2.4 renderer_commit=unknown"],
        )
        self.assertEqual(json.loads(capture.read_text())["args"], [
            "--frame-pipe", "1600x900", "--scene", str(spaced / "config/xplanet.toml"),
            "--project-root", str(spaced), "--live",
        ])
        self.assertFalse((spaced / "output/preview").exists())

    def test_start_runs_the_helper_beside_the_resolved_renderer(self):
        alias = self.base / "linked renderer"
        alias.symlink_to(self.mock)
        helper = self.mock.with_name("xplanet-desktop")
        helper.write_text(
            "#!" + sys.executable + "\n"
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "Path(os.environ['MOCK_HELPER_CAPTURE']).write_text(json.dumps(sys.argv))\n"
        )
        helper.chmod(0o700)
        capture = self.base / "helper-capture.json"
        environment = {**self.environment, "MOCK_HELPER_CAPTURE": str(capture),
                       "XPLANET_V2_MANAGED_BIN": str(alias)}
        result = self.invoke("start", environment)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(capture.read_text()), [
            str(helper), str(self.mock), str(self.root), "300", "120", "0", "--",
            "--scene", str(self.scene), "--project-root", str(self.root), "--live"])
        self.assertFalse(self.capture.exists())
        status_command = (
            'project_root="$1"; script_dir="$project_root/scripts"; '
            'source "$script_dir/lib/xplanet/display.zsh"; desktop_status'
        )
        for expected in ("local.xplanet.desktop", ""):
            status = subprocess.run(
                ["/bin/zsh", "-f", "-c", status_command, "desktop status", str(self.root)],
                env=environment, capture_output=True, text=True, check=False,
            )
            self.assertEqual(status.returncode, 0, status.stderr)
            self.assertEqual(status.stdout.strip(), expected)
            self.assertEqual(self.invoke("stop", environment).returncode, 0)

    def test_fileless_preflight_requires_exact_capability_and_adjacent_real_helper(self):
        helper = self.mock.with_name("xplanet-desktop")
        helper.unlink()
        elsewhere = self.base / "unrelated-helper"
        elsewhere.write_text("#!/bin/sh\nexit 0\n")
        elsewhere.chmod(0o700)
        trace = self.base / "launchctl-trace.txt"
        for capability, link, message in (
            ("Wallpaper backends: appkit, finder", False, "requires a renderer that advertises"),
            ("Frame pipe: 10", False, "requires a renderer that advertises"),
            ("Frame pipe: 1", False, "requires the packaged xplanet-desktop"),
            ("Frame pipe: 1", True, "requires the packaged xplanet-desktop"),
        ):
            with self.subTest(capability=capability, helper_link=link):
                if link:
                    helper.symlink_to(elsewhere)
                for action in ("start", "restart"):
                    result = self.invoke(action, {
                        "MOCK_LAUNCHCTL_TRACE": str(trace), "MOCK_CAPABILITIES": capability})
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn(message, result.stderr)
                    self.assertFalse(trace.exists())

    def test_start_catches_up_monthly_map_even_when_display_already_running(self):
        env, table, trace, capture = self.lifecycle_env()
        (self.root / "images").mkdir()
        maps = self.root / "maps/world"
        maps.mkdir(parents=True)
        for month in (1, 6, 7):
            (maps / f"world.2004{month:02d}.3x5400x2700.png").write_bytes(b"map")
        link = self.root / "images/earth.png"
        link.symlink_to("../maps/world/world.200401.3x5400x2700.png")
        self.policy.write_text('[maps]\nmonthly_set = "world"\n')
        date = Path(env["PATH"].split(":")[0]) / "date"
        for month in (6, 7):
            date.write_text(f'#!/bin/sh\nprintf "%s\\n" "{month:02d}"\n')
            date.chmod(0o700)
            result = self.invoke("start", env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(link.readlink(), Path(f"../maps/world/world.2004{month:02d}.3x5400x2700.png"))
        self.assertFalse(trace.exists())

    def lifecycle_env(self):
        safe_bin = self.base / "lifecycle-bin"
        safe_bin.mkdir()
        stub = "#!" + sys.executable + "\n" + """
import json
import os
from pathlib import Path
import sys
name = Path(sys.argv[0]).name
table_path = Path(os.environ["MOCK_PROCESS_TABLE"])
table = json.loads(table_path.read_text())
args = sys.argv[1:]
if name == "pgrep":
    if os.environ.get("MOCK_PGREP_TRACE"):
        with open(os.environ["MOCK_PGREP_TRACE"], "a") as out: out.write(json.dumps(args)+"\\n")
    if os.environ.get("MOCK_PGREP_ERROR") == "1":
        sys.exit(2)
    if args[:3] != ["-u", str(os.geteuid()), "-x"] :
        sys.exit(4)
    if args[3:] != ["xplanet2"]: sys.exit(1)
    for pid in sorted(table):
        print(pid)
    sys.exit(0 if table else 1)
if name == "kill":
    pid = args[-1]
    if args[0] == "-0":
        sys.exit(0 if pid in table else 1)
    with open(os.environ["MOCK_KILL_TRACE"], "a") as trace:
        trace.write(" ".join(args) + "\\n")
    if os.environ.get("MOCK_KILL_EXIT") != "0":
        sys.exit(int(os.environ["MOCK_KILL_EXIT"]))
    if os.environ.get("MOCK_STAY_RUNNING") != "1":
        table.pop(pid, None)
        table_path.write_text(json.dumps(table))
    sys.exit(0)
sys.exit(4)
"""
        for name in ("pgrep", "kill"):
            binary = safe_bin / name
            binary.write_text(stub)
            binary.chmod(0o700)
        sleep = safe_bin / "sleep"
        sleep.write_text("#!/bin/sh\nexit 0\n")
        sleep.chmod(0o700)
        table = self.base / "processes.json"
        table.write_text("{}")
        trace = self.base / "signals.txt"
        capture = self.base / "lifecycle-capture.json"
        env = {
            "PATH": f"{safe_bin}:{self.environment['PATH']}",
            "MOCK_CAPTURE": str(capture),
            "MOCK_PROCESS_TABLE": str(table),
            "MOCK_KILL_TRACE": str(trace),
            "MOCK_KILL_EXIT": "0",
            "MOCK_STAY_RUNNING": "0",
        }
        return env, table, trace, capture

    def invoke_tty(self, command, env):
        return run_with_terminal_stdout(
            [str(self.wrapper), command], cwd=self.base, env={**self.environment, **env})

    def test_stop_signals_all_current_user_xplanet_processes(self):
        env, table, trace, capture = self.lifecycle_env()
        table.write_text(json.dumps({"101": "first", "202": "second", "303": "third"}))
        stopped = self.invoke("stop", env)
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        self.assertEqual(stopped.stdout, "")
        self.assertEqual(trace.read_text(), "-TERM 101\n-TERM 202\n-TERM 303\n")
        self.assertEqual(json.loads(table.read_text()), {})
        self.assertFalse(capture.exists())

    def test_stop_and_restart_when_not_running(self):
        env, table, trace, capture = self.lifecycle_env()
        stopped = self.invoke("stop", env)
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        self.assertEqual(stopped.stdout, "")
        self.assertFalse(trace.exists())
        restarted = self.invoke("restart", env)
        self.assertEqual(restarted.returncode, 0, restarted.stderr)
        self.assertFalse(trace.exists())
        self.assertNotIn("-fork", json.loads(capture.read_text())["args"])

    def test_restart_stops_desktop_preview_and_other_checkout(self):
        env, table, trace, capture = self.lifecycle_env()
        table.write_text(json.dumps({"101": "desktop", "202": "preview", "303": "other"}))
        result = self.invoke("restart", env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(trace.read_text(), "-TERM 101\n-TERM 202\n-TERM 303\n")
        self.assertEqual(json.loads(table.read_text()), {"909": "desktop"})
        self.assertNotIn("-fork", json.loads(capture.read_text())["args"])

    def test_stop_failure_or_process_inspection_error_prevents_restart(self):
        env, table, trace, capture = self.lifecycle_env()
        table.write_text(json.dumps({"101": "first"}))
        denied = self.invoke("restart", {**env, "MOCK_KILL_EXIT": "37"})
        self.assertEqual(denied.returncode, 2)
        self.assertIn("could not stop", denied.stderr)
        self.assertFalse(capture.exists())
        self.assertEqual(json.loads(table.read_text()), {"101": "first"})
        unknown = self.invoke("restart", {**env, "MOCK_PGREP_ERROR": "1"})
        self.assertEqual(unknown.returncode, 2)
        self.assertIn("could not inspect", unknown.stderr)
        self.assertFalse(capture.exists())

    def test_lingering_process_blocks_restart_and_async_renderer_error_does_not_change_acceptance(self):
        env, table, trace, capture = self.lifecycle_env()
        table.write_text(json.dumps({"101": "first"}))
        lingering = self.invoke("restart", {**env, "MOCK_STAY_RUNNING": "1"})
        self.assertEqual(lingering.returncode, 2)
        self.assertIn("still running after stop", lingering.stderr)
        self.assertFalse(capture.exists())
        table.write_text("{}")
        failed_start = self.invoke("restart", {**env, "MOCK_EXIT": "37"})
        self.assertEqual(failed_start.returncode, 0, failed_start.stderr)
        self.assertTrue(capture.exists())

    def test_lifecycle_status_is_interactive_only_and_errors_use_stderr(self):
        env, table, trace, capture = self.lifecycle_env()
        started, start_output = self.invoke_tty("start", env)
        self.assertEqual(started.returncode, 0, started.stderr)
        self.assertIn("Xplanet desktop start requested; launchd accepted the request.", start_output)
        table.write_text(json.dumps({"101": "first"}))
        stopped, stop_output = self.invoke_tty("stop", env)
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        self.assertIn("Xplanet display stopped.", stop_output)
        restarted, restart_output = self.invoke_tty("restart", env)
        self.assertEqual(restarted.returncode, 0, restarted.stderr)
        self.assertIn("Xplanet desktop start requested; launchd accepted the request.", restart_output)
        self.assertNotIn("Xplanet display stopped.", restart_output)
        self.assertTrue(capture.exists())

    def test_start_twice_uses_one_foreground_job_without_python_runtime(self):
        import plistlib
        env, table, trace, capture = self.lifecycle_env()
        env['TOTALMARKER_PYTHON'] = '/missing/python'
        first = self.invoke('start', env)
        self.assertEqual(first.returncode, 0, first.stderr)
        before = capture.stat().st_mtime_ns
        second = self.invoke('start', env)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(capture.stat().st_mtime_ns, before)
        doc = plistlib.loads((self.base / 'Library/LaunchAgents/local.xplanet.desktop.plist').read_bytes())
        self.assertNotIn('KeepAlive', doc)
        self.assertNotIn('RunAtLoad', doc)
        self.assertEqual(doc['ProgramArguments'], ['/bin/zsh', str(self.root / 'scripts/lib/xplanet/desktop.zsh')])
        self.assertNotIn('-fork', json.loads(capture.read_text())['args'])

    def test_unmanaged_display_requires_explicit_restart(self):
        env, table, trace, capture = self.lifecycle_env()
        table.write_text(json.dumps({'101':'unmanaged', '202':'finite'}))
        result = self.invoke('start', env)
        self.assertEqual(result.returncode, 2)
        self.assertIn('use restart', result.stderr)
        self.assertFalse(trace.exists())
        self.assertFalse(capture.exists())
        restarted = self.invoke('restart', env)
        self.assertEqual(restarted.returncode, 0, restarted.stderr)
        self.assertEqual(trace.read_text(), '-TERM 101\n-TERM 202\n')
        self.assertEqual(json.loads(table.read_text()), {'909':'desktop'})

    def test_stop_removes_job_and_no_restart_occurs(self):
        env, table, trace, capture = self.lifecycle_env()
        calls = self.base / 'launchctl-calls'
        env['MOCK_LAUNCHCTL_TRACE'] = str(calls)
        self.assertEqual(self.invoke('start', env).returncode, 0)
        result = self.invoke('stop', env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(table.read_text()), {})
        before = calls.read_text()
        self.assertIn('bootout gui/', before)
        self.assertEqual(self.invoke('stop', env).returncode, 0)
        self.assertEqual(calls.read_text().count('kickstart '), 1)
        self.assertEqual(json.loads(table.read_text()), {})

    def test_failed_bootout_still_stops_all_processes(self):
        env, table, trace, capture = self.lifecycle_env()
        self.assertEqual(self.invoke('start', env).returncode, 0)
        result = self.invoke('stop', {**env, 'MOCK_BOOTOUT_FAIL':'1'})
        self.assertEqual(result.returncode, 2)
        self.assertIn('desktop job removal failed', result.stderr)
        self.assertEqual(trace.read_text(), '-TERM 909\n')
        self.assertEqual(json.loads(table.read_text()), {})
