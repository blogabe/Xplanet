"""The public entry separates standalone/bootstrap/data and macOS workflows."""
import os
from pathlib import Path
import subprocess

from .support import Sandbox, copy_launcher, write_renderer


class ShellBoundaryTests(Sandbox):
    def setUp(self):
        super().setUp()
        self.scripts = self.root / "scripts"
        self.scripts.mkdir()
        self.entry = self.scripts / "xplanet.sh"
        copy_launcher(self.entry)

    def invoke(self, *args):
        return subprocess.run([str(self.entry), *args], cwd=self.base,
                              capture_output=True, text=True, timeout=5)

    def test_help_and_data_commands_do_not_load_mac_workflows(self):
        # Missing internal platform helpers cannot disable diagnostics/data CLI.
        (self.scripts / "lib").rename(self.base / "unused-helpers")
        result = self.invoke("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        runner = self.scripts / "run-totalmarker"
        runner.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\nexit 37\n')
        runner.chmod(0o755)
        for args in (("quake",), ("health", "--json")):
            with self.subTest(args=args):
                result = self.invoke(*args)
                self.assertEqual(result.returncode, 37, result.stderr)
                self.assertEqual(result.stdout.splitlines(), list(args))

    def test_missing_platform_helper_fails_before_workflow_side_effects(self):
        (self.scripts / "lib/xplanet/display.zsh").unlink()
        before = sorted(p.relative_to(self.root) for p in self.root.rglob("*"))
        result = self.invoke("start")
        self.assertEqual(result.returncode, 2)
        self.assertIn("missing display helpers", result.stderr)
        self.assertEqual(before, sorted(p.relative_to(self.root) for p in self.root.rglob("*")))

    def test_hostile_owned_zshenv_options_are_reset_before_workflow_helpers(self):
        startup=self.base/'owned-zdot'
        startup.mkdir()
        observed=self.base/'shell-options'
        observed.write_text('existing private bytes')
        display=self.scripts/'lib/xplanet/display.zsh'
        original_display=display.read_bytes()
        (startup/'.zshenv').write_text('print -r -- loaded >> "$ZDOTDIR/loaded"\nsetopt NOCLOBBER SH_WORD_SPLIT GLOB_SUBST KSH_ARRAYS\n')
        (self.scripts/'lib/xplanet/display.zsh').write_text(
            'print -r -- "$options[noclobber]:$options[shwordsplit]:$options[globsubst]:$options[ksharrays]" > "$OBSERVED"\n'
            'start_xplanet() { print -r -- fixture-start; }\n')
        result=subprocess.run([str(self.entry),'start'],cwd=self.base,
                              env={**os.environ,'HOME':str(self.base),'ZDOTDIR':str(startup),'OBSERVED':str(observed)},
                              capture_output=True,text=True,timeout=5)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual((startup/'loaded').read_text(),'loaded\n')
        self.assertEqual(observed.read_text(),'off:off:off:off\n')
        self.assertEqual(result.stdout,'fixture-start\n')
        display.write_bytes(original_display)
        config=self.root/'config'
        config.mkdir()
        (config/'launcher.toml').write_text('[maps]\nmonthly_set = "world"\n')
        renderer=self.root/'xplanet2'
        write_renderer(renderer)
        maps=self.root/'maps/world'
        maps.mkdir(parents=True)
        source=maps/'world.200411.3x5400x2700.png'
        source.write_bytes(b'owned map fixture')
        (self.root/'images').mkdir()
        tools=self.root/'bin'
        tools.mkdir()
        date=tools/'date'
        date.write_text('#!/bin/sh\nprintf "11\\n"\n')
        date.chmod(0o700)
        selected=subprocess.run([str(self.entry),'earth'],cwd=self.base,
                                env={**os.environ,'HOME':str(self.base),'ZDOTDIR':str(startup),
                                     'XPLANET_V2_MANAGED_BIN':str(renderer),'PATH':str(tools)+':/usr/bin:/bin'},
                                capture_output=True,text=True,timeout=5)
        self.assertEqual(selected.returncode,0,selected.stderr)
        self.assertIn('Earth map changed',selected.stdout)
        self.assertEqual((self.root/'images/earth.png').readlink(),Path('../maps/world/world.200411.3x5400x2700.png'))
        self.assertEqual(source.read_bytes(),b'owned map fixture')
        self.assertFalse((self.root/'.state/totalmarker/map.lock.d').exists())
        self.assertEqual((startup/'loaded').read_text(),'loaded\nloaded\n')

    def test_renderer_uses_the_c_numeric_locale_only(self):
        root=Path(__file__).resolve().parents[1]
        code=('source "$1"; renderer_numeric_locale; '
              'print -r -- "${LC_ALL-unset}|$LC_NUMERIC|$LC_MESSAGES|$LC_CTYPE"')
        result=subprocess.run(['/bin/zsh','-f','-c',code,'audit',str(root/'scripts/lib/xplanet/display.zsh')],
                              env={**os.environ,'LC_ALL':'C','LC_NUMERIC':'de_DE.UTF-8'},
                              capture_output=True,text=True,check=True)
        self.assertEqual(result.stdout.strip(),'unset|C|C|C')
