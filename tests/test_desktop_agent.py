"""Desktop LaunchAgents ownership and migration, without touching host launchd."""
import json
import os
import plistlib
import pty
import shlex
import shutil
import stat
import subprocess
import unittest

from .support import PROJECT, prepare_fixture
from . import test_launcher_render


class DesktopAgentTests(unittest.TestCase):
    def setUp(self):
        self.fixture = prepare_fixture(self, test_launcher_render.LauncherRenderTests)
        self.base, self.root = self.fixture.base, self.fixture.root
        self.bin = self.fixture.desktop_bin
        self.plist = self.base / 'Library/LaunchAgents/local.xplanet.desktop.plist'
        self.state = self.bin / 'launchctl.json'
        # Restarting a running desktop hands over to the other slot.
        self.alt_plist = self.plist.with_name('local.xplanet.desktop.alt.plist')
        self.alt_state = self.bin / 'launchctl.alt.json'
        self.trace = self.base / 'launchctl.trace'
        self.renders = self.base / 'renders'
        self.fixture.environment.update(HOME=str(self.base),
                                        MOCK_LAUNCHCTL_TRACE=str(self.trace),
                                        MOCK_RENDER_TRACE=str(self.renders))
        # The renderer and every process-control command are fixture-only.
        presenter = self.fixture.mock.with_name('xplanet-desktop')
        presenter.write_text(presenter.read_text().replace(
            'renderer=$1\n', 'printf "render\\n" >> "$MOCK_RENDER_TRACE"\nrenderer=$1\n'))
        kill = self.bin / 'kill'
        kill.write_text('#!/bin/sh\nexit 99\n')
        kill.chmod(0o700)

    def invoke(self, command):
        return self.fixture.invoke(command)

    def success(self, command):
        result = self.invoke(command)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def calls(self):
        return self.trace.read_text().splitlines() if self.trace.exists() else []

    def document(self, root=None):
        root = root or self.root
        return {'Label': 'local.xplanet.desktop',
                'ProgramArguments': ['/bin/zsh', str(root / 'scripts/lib/xplanet/desktop.zsh')],
                'WorkingDirectory': str(root),
                'StandardOutPath': str(root / 'logs/xplanet.log'),
                'StandardErrorPath': str(root / 'logs/xplanet-error.log')}

    def install(self, path=None, root=None):
        path = path or self.plist
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_bytes(plistlib.dumps(self.document(root)))
        path.chmod(0o600)
        return path

    def register(self, path, root=None, **extra):
        self.state.write_text(json.dumps({**self.document(root), '_path': str(path),
                                          '_running': True, **extra}))

    def snapshot(self, path):
        return (path.read_bytes(), stat.S_IMODE(path.stat().st_mode), path.stat().st_ino)

    def assert_not_started_or_stopped(self):
        self.assertFalse(any(line.startswith(('bootstrap ', 'kickstart ', 'bootout '))
                             for line in self.calls()), self.calls())

    def test_desktop_health_binds_latest_frame_to_owned_running_pid(self):
        report = self.bin / "lifecycle-runtime/local.xplanet.desktop.status.plist"
        def run():
            return subprocess.run([str(self.fixture.wrapper), "health", "--desktop"],
                                  cwd=self.base, env=self.fixture.environment,
                                  text=True, capture_output=True, timeout=10)
        self.assertIn("Desktop: not registered", run().stdout)
        self.install()
        self.register(self.plist, _extra_print="\tpid = 902")
        self.assertIn("no bounded frame report", run().stderr)
        record = {"schema": 1, "pid": 903, "phase": "displaying",
                  "renderer": "/fixture/renderer", "scene": "/fixture/scene",
                  "canvas": "3840x1620", "presented": "2026-12-06T20:00:00Z"}
        report.write_bytes(plistlib.dumps(record))
        report.chmod(0o600)
        self.assertIn("waiting for a current frame report", run().stderr)
        record["pid"] = 902
        report.write_bytes(plistlib.dumps(record))
        current = run()
        self.assertEqual(current.returncode, 0, current.stderr)
        self.assertIn("Last good frame (UTC): 2026-12-06T20:00:00Z", current.stdout)
        record.update(phase="holding a good frame", issue="missing marker font")
        report.write_bytes(plistlib.dumps(record))
        failed = run()
        self.assertEqual(failed.returncode, 1, failed.stdout)
        self.assertIn("Latest failure: missing marker font", failed.stdout)
        self.assertIn("Last good frame (UTC): 2026-12-06T20:00:00Z", failed.stdout)
        self.assert_not_started_or_stopped()

    def test_start_stop_start_is_idempotent_and_has_no_login_or_respawn_trigger(self):
        self.success('start')
        original = self.snapshot(self.plist)
        self.success('start')
        self.assertEqual(self.renders.read_text().splitlines(), ['render'])
        self.success('stop')
        self.success('stop')
        self.assertFalse(self.state.exists())
        self.success('start')
        self.assertEqual(self.renders.read_text().splitlines(), ['render', 'render'])
        self.assertEqual(self.snapshot(self.plist), original)
        self.assertEqual(plistlib.loads(self.plist.read_bytes()), self.document())
        self.assertEqual(sum(line.startswith('bootstrap ') for line in self.calls()), 2)
        self.assertFalse((self.root / '.state/xplanet/desktop.plist').exists())

    def register_login_slots(self, job_state="\tjob state = uninitialized"):
        (self.root / 'logs').mkdir(exist_ok=True)
        self.install()
        slot = "local.xplanet.desktop.alt"
        alt = self.plist.with_name(slot + ".plist")
        doc = self.document()
        doc["Label"] = slot
        doc["ProgramArguments"] += [slot, "12345678-90ab-cdef-1234-567890abcdef"]
        alt.write_bytes(plistlib.dumps(doc))
        alt.chmod(0o600)
        alt_state = self.bin / "launchctl.alt.json"
        never_run = "\tactive count = 0\n\truns = 0"
        if job_state is not None:
            never_run += "\n" + job_state
        self.register(self.plist, _running=False, _extra_print=never_run)
        alt_state.write_text(json.dumps(
            {**doc, "_path": str(alt), "_running": False, "_extra_print": never_run}
        ))
        return alt, alt_state

    def test_login_start_recovers_two_owned_never_run_slots(self):
        alt, alt_state = self.register_login_slots()
        original = self.snapshot(self.plist)
        self.success("start")
        self.assertFalse(alt.exists())
        self.assertFalse(alt_state.exists())
        self.assertEqual(self.snapshot(self.plist), original)
        self.assertEqual(self.renders.read_text().splitlines(), ["render"])

    def test_login_start_recovers_owned_never_run_slots_without_job_state(self):
        # Some macOS releases omit the internal job state for idle registrations.
        alt, alt_state = self.register_login_slots(job_state=None)
        original = self.snapshot(self.plist)
        self.success("start")
        self.assertFalse(alt.exists())
        self.assertFalse(alt_state.exists())
        self.assertEqual(self.snapshot(self.plist), original)
        self.assertEqual(self.renders.read_text().splitlines(), ["render"])

    def test_login_start_refuses_other_or_ambiguous_job_states(self):
        for job_state in ("\tjob state = running", "\tjob state = ",
                          "\tjob state = uninitialized\n\tjob state = running",
                          "\tjob state = uninitialized\n\tjob state = uninitialized"):
            with self.subTest(job_state=job_state):
                alt, alt_state = self.register_login_slots(job_state=job_state)
                files = (self.plist, self.state, alt, alt_state)
                original = [self.snapshot(path) for path in files]
                refused = self.invoke("start")
                self.assertEqual(refused.returncode, 2, refused.stderr)
                self.assertIn("two Xplanet desktop slots", refused.stderr)
                self.assertEqual([self.snapshot(path) for path in files], original)
                self.assert_not_started_or_stopped()

    def test_login_start_requires_inactive_never_run_evidence_without_job_state(self):
        for extra_print in ("\tactive count = 0", "\truns = 0",
                            "\tactive count = 1\n\truns = 0",
                            "\tactive count = 0\n\truns = 1",
                            "\tactive count = 0\n\truns = 0\n\tpid = 909",
                            "\tactive count = 0\n\truns = 0\n\truns = 1",
                            "\tactive count = 0\n\truns = 0\n\tstate = running"):
            with self.subTest(extra_print=extra_print):
                alt, alt_state = self.register_login_slots(job_state=None)
                doc = json.loads(alt_state.read_text())
                doc["_extra_print"] = extra_print
                alt_state.write_text(json.dumps(doc))
                files = (self.plist, self.state, alt, alt_state)
                original = [self.snapshot(path) for path in files]
                refused = self.invoke("start")
                self.assertEqual(refused.returncode, 2, refused.stderr)
                self.assertIn("two Xplanet desktop slots", refused.stderr)
                self.assertEqual([self.snapshot(path) for path in files], original)
                self.assert_not_started_or_stopped()

    def test_login_start_keeps_files_when_bootout_fails(self):
        alt, alt_state = self.register_login_slots()
        files = (self.plist, self.state, alt, alt_state)
        original = [self.snapshot(path) for path in files]
        self.fixture.environment["MOCK_BOOTOUT_FAIL"] = "1"
        refused = self.invoke("start")
        self.assertEqual(refused.returncode, 2, refused.stderr)
        self.assertIn("two Xplanet desktop slots", refused.stderr)
        self.assertEqual([self.snapshot(path) for path in files], original)
        self.assertFalse(any(line.startswith("kickstart ") for line in self.calls()))

    def test_start_preserves_dual_slots_if_one_has_run_or_is_unverified(self):
        for scenario in ("ran", "running", "foreign-plist"):
            with self.subTest(scenario=scenario):
                alt, alt_state = self.register_login_slots()
                if scenario == "foreign-plist":
                    doc = plistlib.loads(alt.read_bytes())
                    doc["RunAtLoad"] = True
                    alt.write_bytes(plistlib.dumps(doc))
                else:
                    doc = json.loads(alt_state.read_text())
                    doc["_running"] = scenario == "running"
                    doc["_extra_print"] = "\tactive count = 0\n\truns = 1"
                    alt_state.write_text(json.dumps(doc))
                files = (self.plist, self.state, alt, alt_state)
                original = [self.snapshot(path) for path in files]
                refused = self.invoke("start")
                self.assertEqual(refused.returncode, 2, refused.stderr)
                self.assertIn("two Xplanet desktop slots", refused.stderr)
                self.assertEqual([self.snapshot(path) for path in files], original)
                self.assert_not_started_or_stopped()

    def test_start_repairs_missing_plist_without_replacing_running_job(self):
        self.register(self.plist)
        before = self.state.read_bytes()
        self.success("start")
        self.assertEqual(plistlib.loads(self.plist.read_bytes()), self.document())
        self.assertEqual(self.state.read_bytes(), before)
        self.assertFalse(self.renders.exists())
        self.assertFalse(any(line.startswith(("bootstrap ", "bootout ")) for line in self.calls()))
        self.success("stop")
        self.assertFalse(self.state.exists())

    def test_start_recovers_missing_generated_handoff_plist(self):
        token = "12345678-90ab-cdef-1234-567890abcdef"
        for slot in ("local.xplanet.desktop.alt", "local.xplanet.desktop"):
            with self.subTest(slot=slot):
                path = self.plist.with_name(slot + ".plist")
                state = self.bin / ("launchctl.alt.json" if slot.endswith(".alt") else "launchctl.json")
                doc = self.document()
                doc["Label"] = slot
                doc["ProgramArguments"] += [slot, token]
                state.write_text(json.dumps({**doc, "_path": str(path), "_running": True}))
                before = state.read_bytes()
                self.success("start")
                self.assertEqual(plistlib.loads(path.read_bytes()), doc)
                self.assertEqual(state.read_bytes(), before)
                self.assertFalse(self.renders.exists())
                self.assertFalse(any(line.startswith(("bootstrap ", "bootout ")) for line in self.calls()))
                self.success("stop")
                self.assertFalse(state.exists())
                path.unlink()
                self.trace.unlink()

    def test_missing_handoff_plist_rejects_wrong_slot_or_invalid_generation(self):
        slot = "local.xplanet.desktop.alt"
        path = self.plist.with_name(slot + ".plist")
        state = self.bin / "launchctl.alt.json"
        for extra in ([], ["local.xplanet.desktop", "12345678-90ab-cdef-1234-567890abcdef"],
                      [slot, "bad-token"], [slot, "12345678-90ab-cdef-1234-567890abcdef", "extra"]):
            with self.subTest(extra=extra):
                doc = self.document()
                doc["Label"] = slot
                doc["ProgramArguments"] += extra
                state.write_text(json.dumps({**doc, "_path": str(path), "_running": True}))
                before = state.read_bytes()
                result = self.invoke("start")
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertFalse(path.exists())
                self.assertEqual(state.read_bytes(), before)
                self.assert_not_started_or_stopped()

    def test_restart_repairs_missing_plist_then_restarts_once(self):
        self.register(self.plist, _running=False)
        self.success("restart")
        self.assertEqual(plistlib.loads(self.plist.read_bytes()), self.document())
        self.assertEqual(self.renders.read_text().splitlines(), ["render"])
        self.assertEqual(sum(line.startswith("bootout ") for line in self.calls()), 1)
        self.assertEqual(sum(line.startswith("bootstrap ") for line in self.calls()), 1)

    def test_missing_plist_cannot_adopt_unverified_loaded_job(self):
        for changed in (
            {"ProgramArguments": ["/bin/zsh", "/other/desktop.zsh"]},
            {"StandardOutPath": "/tmp/outside"},
            {"StandardErrorPath": "/tmp/outside"},
            {"WorkingDirectory": str(self.base)},
            {"_properties": "inferred program | runatload"},
            {"_extra_print": "\tevent triggers = {\n\t}"},
            {"_extra_print": "\tpath = " + str(self.plist)},
            {"_extra_print": "\tenvironment = {\n\t\tZDOTDIR => /outside\n\t}"},
        ):
            with self.subTest(changed=changed):
                self.register(self.plist, **changed)
                original = self.state.read_bytes()
                for command in ("start", "restart"):
                    result = self.invoke(command)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertEqual(self.state.read_bytes(), original)
                    self.assertFalse(self.plist.exists())
                self.assert_not_started_or_stopped()

    def test_missing_template_does_not_stop_loaded_job(self):
        self.register(self.plist)
        original = self.state.read_bytes()
        template = self.root / "scripts/launchd/local.xplanet.desktop.plist.template"
        template.unlink()
        result = self.invoke("restart")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("template is missing", result.stderr)
        self.assertEqual(self.state.read_bytes(), original)
        self.assertFalse(self.plist.exists())
        self.assert_not_started_or_stopped()

    def test_legacy_registration_start_preserves_and_restart_migrates(self):
        legacy = self.install(self.root / '.state/xplanet/desktop.plist')
        original = self.snapshot(legacy)
        self.register(legacy)
        job = self.state.read_bytes()
        result = self.invoke('start')
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn('restart', result.stderr)
        self.assertEqual(self.state.read_bytes(), job)
        self.assertFalse(self.plist.exists())
        self.assert_not_started_or_stopped()
        self.success('restart')
        self.assertFalse(self.state.exists())
        self.assertEqual(json.loads(self.alt_state.read_text())['_path'], str(self.alt_plist))
        self.assertEqual(self.snapshot(legacy), original)
        self.assertEqual(self.renders.read_text().splitlines(), ['render'])

    def test_own_existing_plist_and_parent_permissions_are_preserved(self):
        self.install()
        self.plist.chmod(0o640)
        self.plist.parent.chmod(0o750)
        self.plist.parent.parent.chmod(0o710)
        original = self.snapshot(self.plist)
        modes = [stat.S_IMODE(p.stat().st_mode) for p in
                 (self.base, self.plist.parent.parent, self.plist.parent)]
        self.success('start')
        self.assertEqual(self.snapshot(self.plist), original)
        self.success('restart')
        self.assertEqual([stat.S_IMODE(p.stat().st_mode) for p in
                          (self.base, self.plist.parent.parent, self.plist.parent)], modes)

    def test_reusing_own_plist_recreates_missing_logs(self):
        self.install()
        original = self.snapshot(self.plist)
        logs = self.root / 'logs'
        self.assertFalse(logs.exists())
        self.success('start')
        self.assertTrue(logs.is_dir())
        self.assertEqual(stat.S_IMODE(logs.stat().st_mode), 0o700)
        self.assertEqual(self.snapshot(self.plist), original)
        self.assertEqual(self.renders.read_text().splitlines(), ['render'])

    def test_restart_missing_logs_readonly_project_preserves_running_job(self):
        self.install()
        self.register(self.plist)
        self.assertFalse((self.root / 'logs').exists())
        original, job = self.snapshot(self.plist), self.state.read_bytes()
        mode = stat.S_IMODE(self.root.stat().st_mode)
        try:
            self.root.chmod(0o500)
            result = self.invoke('restart')
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn('log parent', result.stderr)
            self.assertEqual(self.state.read_bytes(), job)
            self.assertEqual(self.snapshot(self.plist), original)
            self.assertEqual(stat.S_IMODE(self.root.stat().st_mode), 0o500)
            self.assertFalse((self.root / 'logs').exists())
            self.assert_not_started_or_stopped()
        finally:
            self.root.chmod(mode)

    def test_stop_works_with_readonly_launchagents_directory(self):
        self.success('start')
        original = self.snapshot(self.plist)
        mode = stat.S_IMODE(self.plist.parent.stat().st_mode)
        self.trace.unlink()
        try:
            self.plist.parent.chmod(0o500)
            self.success('stop')
            self.assertFalse(self.state.exists())
            self.assertEqual(self.snapshot(self.plist), original)
            self.assertEqual(stat.S_IMODE(self.plist.parent.stat().st_mode), 0o500)
            self.assertEqual(sum(line.startswith('bootout ') for line in self.calls()), 1)
            self.assertFalse(any(line.startswith(('bootstrap ', 'kickstart ')) for line in self.calls()))
        finally:
            self.plist.parent.chmod(mode)

    def test_publication_directory_race_cannot_deposit_plist_inside_directory(self):
        helper = self.root / 'scripts/lib/xplanet/desktop-agent.zsh'
        stub = self.bin / 'race-link'
        stub.write_text('#!/bin/sh\nmkdir -m 700 "$2" || exit 98\nexec /bin/link "$@"\n')
        stub.chmod(0o700)
        text = helper.read_text()
        original = '/bin/link "$temporary" "$desktop_plist"'
        self.assertIn(original, text)
        helper.write_text(text.replace(original, shlex.quote(str(stub)) + ' "$temporary" "$desktop_plist"'))
        result = self.invoke('start')
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn('appeared during preparation', result.stderr)
        self.assertTrue(self.plist.is_dir())
        self.assertEqual(list(self.plist.iterdir()), [])
        self.assertEqual(list(self.plist.parent.iterdir()), [self.plist])
        self.assert_not_started_or_stopped()

    def test_other_managed_checkout_requires_explicit_restart(self):
        other = self.base / 'other checkout'
        shutil.copytree(self.root, other)
        self.install(root=other)
        self.plist.chmod(0o640)
        self.register(self.plist, root=other)
        original, job = self.snapshot(self.plist), self.state.read_bytes()
        result = self.invoke('start')
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(self.snapshot(self.plist), original)
        self.assertEqual(self.state.read_bytes(), job)
        self.assert_not_started_or_stopped()
        self.success('restart')
        self.assertFalse(self.plist.exists())
        alternate = plistlib.loads(self.alt_plist.read_bytes())
        self.assertEqual(alternate['WorkingDirectory'], str(self.root))
        self.assertEqual(stat.S_IMODE(self.alt_plist.stat().st_mode), 0o600)

    def test_foreign_or_modified_plist_is_never_overwritten(self):
        for modification in ({'Label': 'unrelated'}, {'RunAtLoad': True},
                             {'KeepAlive': False}, {'UserProperty': 'keep'},
                             {'ProgramArguments': ['/bin/sh', '/other/program']}):
            with self.subTest(modification=modification):
                self.install()
                self.plist.write_bytes(plistlib.dumps({**self.document(), **modification}))
                original = self.snapshot(self.plist)
                for command in ('start', 'restart'):
                    result = self.invoke(command)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertEqual(self.snapshot(self.plist), original)
                self.assert_not_started_or_stopped()

    def test_linked_plist_does_not_change_link_or_target(self):
        target = self.install(self.base / 'outside.plist')
        original = self.snapshot(target)
        self.plist.parent.mkdir(parents=True)
        self.plist.symlink_to(target)
        for command in ('start', 'restart'):
            self.assertEqual(self.invoke(command).returncode, 2)
            self.assertEqual(self.plist.readlink(), target)
            self.assertEqual(self.snapshot(target), original)
        self.assert_not_started_or_stopped()

    def test_writable_plist_is_refused_without_chmod(self):
        self.install()
        self.plist.chmod(0o666)
        original = self.snapshot(self.plist)
        for command in ('start', 'restart'):
            self.assertEqual(self.invoke(command).returncode, 2)
            self.assertEqual(self.snapshot(self.plist), original)
        self.assert_not_started_or_stopped()

    def test_file_in_place_of_launchagents_directory_is_preserved(self):
        self.plist.parent.parent.mkdir(mode=0o700)
        self.plist.parent.write_bytes(b'user file, not a directory')
        self.plist.parent.chmod(0o600)
        original = self.snapshot(self.plist.parent)
        for command in ('start', 'restart'):
            self.assertEqual(self.invoke(command).returncode, 2)
            self.assertEqual(self.snapshot(self.plist.parent), original)
        self.assert_not_started_or_stopped()

    def test_unsafe_directory_modes_are_refused_without_chmod(self):
        self.install()
        original = self.snapshot(self.plist)
        for directory in (self.base, self.plist.parent.parent, self.plist.parent):
            mode = stat.S_IMODE(directory.stat().st_mode)
            try:
                directory.chmod(0o777)
                for command in ('start', 'restart'):
                    self.assertEqual(self.invoke(command).returncode, 2)
                    self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o777)
                    self.assertEqual(self.snapshot(self.plist), original)
            finally:
                directory.chmod(mode)
        self.assert_not_started_or_stopped()

    def test_linked_launchagents_directory_is_refused(self):
        outside = self.base / 'outside'
        outside.mkdir()
        sentinel = outside / 'keep'
        sentinel.write_bytes(b'untouched')
        self.plist.parent.parent.mkdir()
        self.plist.parent.symlink_to(outside, target_is_directory=True)
        original = self.snapshot(sentinel)
        for command in ('start', 'restart'):
            self.assertEqual(self.invoke(command).returncode, 2)
            self.assertEqual(self.plist.parent.readlink(), outside)
            self.assertEqual(list(outside.iterdir()), [sentinel])
            self.assertEqual(self.snapshot(sentinel), original)
        self.assert_not_started_or_stopped()

    def test_foreign_loaded_job_is_not_kickstarted_or_stopped(self):
        self.install()
        original = self.snapshot(self.plist)
        for modification in ({'ProgramArguments': ['/bin/sh', '/unrelated']},
                             {'_path': str(self.base / 'foreign.plist')},
                             {'WorkingDirectory': str(self.base)}):
            with self.subTest(modification=modification):
                self.register(self.plist, **modification)
                job = self.state.read_bytes()
                for command in ('start', 'stop', 'restart'):
                    result = self.invoke(command)
                    self.assertEqual(result.returncode, 2)
                    if command == "stop":
                        self.assertIn("could not be verified; no job was stopped", result.stderr)
                        self.assertIn("launchctl print gui/", result.stderr)
                        self.assertFalse(self.renders.exists())
                    self.assertEqual(self.state.read_bytes(), job)
                    self.assertEqual(self.snapshot(self.plist), original)
        self.assert_not_started_or_stopped()

    def test_foreign_bootstrap_winner_is_not_kickstarted(self):
        stub = self.bin / 'launchctl'
        text = stub.read_text()
        text = text.replace("if args[0]=='bootstrap':", """if args[0]=='bootstrap':
    doc=plistlib.loads(Path(args[2]).read_bytes())
    doc.update(_path=args[2], ProgramArguments=['/bin/sh', '/foreign'])
    state.write_text(json.dumps(doc))
    raise SystemExit(5)
if False:""")
        stub.write_text(text)
        result = self.invoke('start')
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertTrue(any(line.startswith('bootstrap ') for line in self.calls()))
        self.assertFalse(any(line.startswith(('kickstart ', 'bootout ')) for line in self.calls()))
        self.assertEqual(json.loads(self.state.read_text())['ProgramArguments'], ['/bin/sh', '/foreign'])

    def test_restart_configuration_preflight_preserves_running_job(self):
        self.success('start')
        original, job = self.snapshot(self.plist), self.state.read_bytes()
        self.trace.unlink()
        selector = self.root / 'config/desktop-v2.scene'
        selector.write_text('v1 ' + 'a' * 64 + '\n')
        result = self.invoke('restart')
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn('TOML selection could not be verified', result.stderr)
        self.assertEqual(self.state.read_bytes(), job)
        self.assertEqual(self.snapshot(self.plist), original)
        self.assert_not_started_or_stopped()

    def test_restart_with_missing_bound_renderer_keeps_running_job(self):
        self.success('start')
        original, job = self.snapshot(self.plist), self.state.read_bytes()
        renders = self.renders.read_bytes()
        self.trace.unlink()

        binding = self.root / '.state/xplanet/renderer.path'
        binding.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        keg = self.base / 'opt/xplanet2'
        keg.parent.mkdir()
        keg.symlink_to(self.base / 'missing-cellar-keg')
        binding.write_text(str(keg / 'bin/xplanet2') + '\n')
        binding.chmod(0o600)
        (self.root / 'config/launcher.toml').write_text('[desktop]\nscene = "stock"\n')

        # Even a usable xplanet2 on PATH must not replace the binding.
        shutil.copy2(self.fixture.mock, self.bin / 'xplanet2')
        self.fixture.environment['XPLANET_V2_MANAGED_BIN'] = ''
        result = self.invoke('restart')
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn('the bound v2 executable is unavailable', result.stderr)
        self.assertEqual(self.state.read_bytes(), job)
        self.assertEqual(self.snapshot(self.plist), original)
        self.assertEqual(self.renders.read_bytes(), renders)
        self.assert_not_started_or_stopped()

    def test_native_lifecycle_never_invokes_python(self):
        attempted = self.base / 'python-attempted'
        for name in ('python', 'python3'):
            stub = self.bin / name
            stub.write_text('#!/bin/sh\ntouch "' + str(attempted) + '"\nexit 97\n')
            stub.chmod(0o700)
        for command in ('start', 'start', 'restart', 'stop'):
            self.success(command)
        self.assertFalse(attempted.exists())


class WallpaperCleanupLifecycleTests(unittest.TestCase):
    def test_standalone_requires_stopped_desktop_before_and_after_preview(self):
        script = """
source scripts/lib/xplanet/wallpaper-cleanup.zsh || exit
wallpaper_cleanup_require_terminal() { return 0; }
fail() { print -ru2 -- "$1"; exit 2; }
prepared=no
wallpaper_cleanup_assert_stopped() {
    print "guard:$prepared"
    if [[ "$CASE" == early && "$prepared" == no ]]; then
        fail "desktop running before preview"
    fi
    if [[ "$CASE" == late && "$prepared" == yes ]]; then
        fail "desktop running after preview"
    fi
}
wallpaper_cleanup_python() {
    case "$1" in
        prepare) print preview; prepared=yes ;;
        apply) print apply ;;
        *) fail "unexpected cleanup command" ;;
    esac
}
_restart_xplanet() { fail "unexpected restart"; }
wallpaper_cleanup_transaction standalone
"""
        cases = (("early", 2, ["guard:no"], "desktop running before preview"),
                 ("late", 2, ["guard:no", "preview", "guard:yes"],
                  "desktop running after preview"),
                 ("stopped", 0, ["guard:no", "preview", "guard:yes", "apply"], ""))
        for case, status, trace, error in cases:
            with self.subTest(case=case):
                result = subprocess.run(["/bin/zsh", "-fc", script], cwd=PROJECT,
                                        env={**os.environ, "CASE": case},
                                        capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertEqual(result.stdout.splitlines(), trace)
                self.assertEqual(result.stderr.strip(), error)

    def test_cancel_before_any_lifecycle_action(self):
        script = """
source scripts/lib/xplanet/wallpaper-cleanup.zsh
wallpaper_cleanup_python() { print preview; return 4; }
_restart_xplanet() { print unexpected-restart; }
wallpaper_cleanup_transaction restart
"""
        master, slave = pty.openpty()
        try:
            result = subprocess.run(["/bin/zsh", "-fc", script], cwd=PROJECT,
                                    stdin=slave, stderr=slave, stdout=subprocess.PIPE,
                                    text=True, timeout=5)
        finally:
            os.close(master)
            os.close(slave)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.splitlines(), ["preview"])
