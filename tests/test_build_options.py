"""Homebrew formula and receipt checks with isolated command stubs."""
import copy
import fcntl
import json
import os
import select
import shlex
import subprocess
import sys
import termios
import time

from .support import PROJECT, Sandbox
from .support_terminal import open_terminal

FORMULA = "blogabe/xplanet/xplanet2"
FORMULA_INFO = {"formulae": [{"full_name": FORMULA, "options": []}]}
INFO_CALL = ["info", "--json=v2", "--formula", FORMULA]


class BuildOptionsTests(Sandbox):
    def setUp(self):
        super().setUp()
        self.metadata = self.base / "formula metadata.json"
        self.metadata.write_text(json.dumps(FORMULA_INFO))
        self.receipt = self.base / "INSTALL_RECEIPT.json"
        self.write_receipt([])
        self.trace = self.base / "brew-calls.jsonl"
        self.scratch = self.base / "temporary-files"
        self.scratch.mkdir()
        brew = self.base / "brew"
        brew.write_text("#!" + sys.executable + "\n" + r'''
import json
import os
from pathlib import Path
import sys
args = sys.argv[1:]
with open(os.environ["TEST_BREW_TRACE"], "a") as trace:
    trace.write(json.dumps(args) + "\n")
if args != ["info", "--json=v2", "--formula", "blogabe/xplanet/xplanet2"]:
    sys.exit("Unexpected fake brew command: " + repr(args))
if os.environ.get("TEST_BREW_INFO_FAIL") == "1":
    sys.exit(1)
sys.stdout.write(Path(os.environ["TEST_FORMULA_METADATA"]).read_text())
''')
        brew.chmod(0o700)
        self.harness = self.base / "harness.zsh"
        self.harness.write_text(
            "emulate -LR zsh\nsetopt nounset\n"
            "brew_bin=" + shlex.quote(str(brew)) + "\n"
            "package_formula=" + FORMULA + "\n"
            "source " + shlex.quote(str(PROJECT / "scripts/lib/xplanet/build-options.zsh"))
            + ' || exit $?\n"$@"\n')
        self.environment = {
            **os.environ, "TMPDIR": str(self.scratch), "TERM": "dumb",
            "TEST_FORMULA_METADATA": str(self.metadata),
            "TEST_BREW_TRACE": str(self.trace),
        }

    def write_receipt(self, options):
        self.receipt.write_text(json.dumps({"used_options": options}))

    def shell(self, *args, **environment):
        result = subprocess.run(
            ["/bin/zsh", "-f", str(self.harness), *map(str, args)],
            env={**self.environment, **environment}, capture_output=True,
            input="", text=True, timeout=15)
        self.assertEqual(list(self.scratch.iterdir()), [])
        return result

    def calls(self):
        if not self.trace.exists():
            return []
        return [json.loads(line) for line in self.trace.read_text().splitlines()]

    def test_fixed_profile_is_accepted_without_a_menu(self):
        for args in (("install", ""), ("install", "", "--defaults"),
                     ("install", "", "--keep-options"), ("update", self.receipt),
                     ("update", self.receipt, "--keep-options")):
            with self.subTest(args=args):
                self.trace.unlink(missing_ok=True)
                result = self.shell("review_formula", *args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.calls(), [INFO_CALL])

    def test_build_flags_are_refused_before_homebrew(self):
        for args in (("install", "", "--with-cspice"), ("update", self.receipt, "--defaults"),
                     ("install", "", "--defaults", "--keep-options")):
            with self.subTest(args=args):
                result = self.shell("review_formula", *args)
                self.assertEqual(result.returncode, 2)
                self.assertIn("takes no build flags", result.stderr)
        self.assertEqual(self.calls(), [])

    def test_failed_or_unexpected_metadata_is_refused(self):
        failed = self.shell("review_formula", "install", "", TEST_BREW_INFO_FAIL="1")
        self.assertEqual(failed.returncode, 2)
        self.assertIn("Could not read xplanet2 metadata", failed.stderr)
        invalid = ["not JSON", "{}", json.dumps({"formulae": FORMULA_INFO["formulae"] * 2})]
        for field, value in (("full_name", "homebrew/core/xplanet2"), ("options", 0),
                             ("options", [{"option": "--with-extra", "description": "Extra"}])):
            data = copy.deepcopy(FORMULA_INFO)
            data["formulae"][0][field] = value
            invalid.append(json.dumps(data))
        for metadata in invalid:
            with self.subTest(metadata=metadata):
                self.metadata.write_text(metadata)
                result = self.shell("review_formula", "install", "")
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)

    def test_receipt_must_record_no_build_options(self):
        accepted = self.shell("verify_build_options", self.receipt)
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        for options in (["--with-extra"], 0, "0", {}, None):
            with self.subTest(options=options):
                self.write_receipt(options)
                for command in (("verify_build_options", self.receipt),
                                ("review_formula", "update", self.receipt)):
                    result = self.shell(*command)
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    self.assertIn("unexpected build options", result.stderr)
        self.receipt.write_text("not JSON")
        self.assertEqual(self.shell("verify_build_options", self.receipt).returncode, 2)

    def test_command_arguments(self):
        for args in (("install",), ("install", "--defaults"), ("install", "--keep-options"),
                     ("install", "--help"), ("update",), ("update", "--keep-options")):
            with self.subTest(valid=args):
                self.assertEqual(self.shell("build_options_arguments", *args).returncode, 0)
        for args in (("update", "--defaults"), ("install", "--defaults", "--defaults"),
                     ("install", "--with-cspice"), ("install", "--defaults=1")):
            with self.subTest(invalid=args):
                self.assertEqual(self.shell("build_options_arguments", *args).returncode, 2)

    def test_terminal_review_needs_an_explicit_yes(self):
        for answer, expected in ((b"y\n", 0), (b"Y\n", 0), (b"n\n", 3), (b"\n", 3), (b"\x04", 3)):
            with self.subTest(answer=answer):
                master, slave, _ = open_terminal(rows=30, columns=100)
                process = subprocess.Popen(
                    ["/bin/zsh", "-f", str(self.harness), "review_formula", "install", ""],
                    stdin=slave, stdout=slave, stderr=slave, env=self.environment,
                    start_new_session=True,
                    preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0))
                output = b""
                try:
                    deadline = time.monotonic() + 15
                    while b"[y/N] " not in output and time.monotonic() < deadline:
                        if select.select([master], [], [], .05)[0]:
                            output += os.read(master, 65536)
                    self.assertIn(b"Use the fixed xplanet2 build profile? [y/N] ", output)
                    if answer == b"\x04":
                        # zsh prints the prompt just before it starts to read.
                        state = ""
                        while not state.startswith("S") and time.monotonic() < deadline:
                            state = subprocess.check_output(
                                ["/bin/ps", "-o", "state=", "-p", str(process.pid)], text=True).strip()
                        self.assertTrue(state.startswith("S"), (state, output))
                    os.write(master, answer)
                    # macOS holds an exiting process until its terminal output is read.
                    while process.poll() is None and time.monotonic() < deadline:
                        if select.select([master], [], [], .05)[0]:
                            output += os.read(master, 65536)
                    self.assertEqual(process.poll(), expected, output)
                finally:
                    if process.poll() is None:
                        process.kill()
                    os.close(slave)
                    os.close(master)
                    process.wait()
                self.assertEqual(list(self.scratch.iterdir()), [])
