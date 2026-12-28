"""Update a real 2.x Homebrew install while a Configurator scene is applied.

For a disposable Apple-silicon Mac only: this taps blogabe/xplanet from local
mirrors, installs and upgrades xplanet2, and starts the desktop job. It refuses
to run on a Mac that already has any of them, or an ~/.xplanet.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import signal
import subprocess
import time

FORMULA = "blogabe/xplanet/xplanet2"
SCENE = """schema_version = 1
[target]
body = "earth"
[camera]
projection = "orthographic"
[clock]
utc = "2026-12-05T00:00:00Z"
[maps]
solid_rgb = [80, 100, 130]
[output]
width = 640
height = 360
"""


def run(*args, cwd=None, ok=True, **env):
    print("+", *args, flush=True)
    result = subprocess.run(
        list(map(str, args)),
        cwd=cwd,
        env={**os.environ, **env},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    )
    print(result.stdout[-6000:], flush=True)
    if ok is not None:
        require((result.returncode == 0) == ok, f"unexpected exit {result.returncode}: {args}")
    return result.stdout.strip()


def require(condition, message):
    if not condition:
        raise SystemExit(f"FAILED: {message}")


class Rehearsal:
    def __init__(self, options):
        self.options = options
        self.work = options.work.resolve()
        self.root = self.work / "checkout"
        self.xp = self.root / "scripts/xplanet.sh"
        self.selector = self.root / "config/desktop-v2.scene"
        self.tap_work, self.tap = self.work / "tap", self.work / "homebrew-xplanet.git"
        self.launcher_work, self.launcher = self.work / "launcher", self.work / "launcher.git"

    def refuse_a_used_mac(self):
        cellar = Path(run("brew", "--cellar"))
        taps = Path(run("brew", "--repository")) / "Library/Taps"
        for path in (
            cellar / "xplanet2",
            taps / "blogabe/homebrew-xplanet",
            Path.home() / ".xplanet",
        ):
            require(not path.exists(), f"this Mac is in use: {path} exists")
        for slot in ("local.xplanet.desktop", "local.xplanet.desktop.alt"):
            run("launchctl", "print", f"gui/{os.getuid()}/{slot}", ok=False)
        self.cellar = cellar / "xplanet2"
        self.linked = cellar.parent / "bin/xplanet2"
        self.opt = cellar.parent / "opt/xplanet2"

    def publish(self, work, mirror, message):
        run(
            "git",
            "-C",
            work,
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "--allow-empty",
            "-am",
            message,
        )
        run("git", "-C", work, "push", "-q", mirror, "HEAD:refs/heads/main")

    def prepare(self):
        self.work.mkdir(parents=True)
        for source, commit, work, mirror in (
            (self.options.tap, self.options.old_tap, self.tap_work, self.tap),
            (self.options.launcher, self.options.old_launcher, self.launcher_work, self.launcher),
        ):
            run("git", "clone", "-q", source, work)
            run("git", "-C", work, "checkout", "-q", "--detach", commit)
            run("git", "init", "-q", "--bare", "-b", "main", mirror)
            run("git", "-C", work, "push", "-q", mirror, "HEAD:refs/heads/main")
        run("git", "clone", "-q", self.launcher, self.root)
        run("brew", "tap", "blogabe/xplanet", self.tap)
        run("brew", "trust", "--formula", FORMULA)
        run("brew", "install", "--formula", "--build-from-source", FORMULA)
        self.old = self.opt.resolve()
        (self.root / "config/launcher.toml").write_text(
            "schema_version = 1\n[desktop]\nlive = false\n"
        )
        (self.root / "config/xplanet.toml").write_text(SCENE)
        (self.root / "config/applied.toml").write_text(SCENE.replace("80, 100, 130", "130, 60, 40"))
        self.apply("custom")
        run(self.xp, "start")
        self.first = self.wait_for_frame(self.old)
        # A bare update needs the binding that start just saved.
        require((self.root / ".state/xplanet/renderer.path").is_file(), "start saved no binding")
        self.kept = [self.selector, self.root / "config/applied.toml"] + [
            self.old / path
            for path in (
                "INSTALL_RECEIPT.json",
                "libexec/bin/xplanet2",
                "libexec/bin/xplanet-desktop",
            )
        ]
        self.before = self.snapshot()
        # Another checkout's reference, without a final newline.
        self.other = self.work / "another-checkout.scene"
        self.other.touch()
        (self.old / ".keepme").write_text(str(self.other))

    def require_reference(self, keg, *others):
        lines = (keg / ".keepme").read_text().splitlines()
        require(lines == [*map(str, others), str(self.selector)], f"{keg}: .keepme is {lines}")

    def apply(self, expected):
        receipt = self.work / f"review-{time.time_ns()}.json"
        run(
            self.xp,
            "config",
            "--review-toml-handoff",
            self.root / "config/applied.toml",
            "--receipt",
            receipt,
        )
        run(self.xp, "config", "--select-toml-handoff", receipt, "--expect-selected", expected)
        require(self.selector.read_bytes() == receipt.read_bytes(), "Apply stored another receipt")

    def selection_id(self):
        return hashlib.sha256(self.selector.read_bytes()).hexdigest()

    def snapshot(self):
        # The receipt binds the executable's inode and ctime, not only its bytes.
        return [(p.read_bytes(), p.stat().st_ino, p.stat().st_ctime_ns) for p in self.kept]

    def status(self):
        folder = Path(run("getconf", "DARWIN_USER_TEMP_DIR"))
        found = []
        for slot in ("local.xplanet.desktop", "local.xplanet.desktop.alt"):
            job = subprocess.run(
                ["launchctl", "print", f"gui/{os.getuid()}/{slot}"], capture_output=True, text=True
            ).stdout
            pid = re.search(r"^\tpid = (\d+)$", job, re.M)
            report = folder / f"{slot}.status.plist"
            if pid and report.is_file():
                value = plistlib.loads(report.read_bytes())
                if value["pid"] == int(pid[1]):
                    found.append(value)
        return found[0] if len(found) == 1 else None

    def wait_for_frame(self, keg, after=None, seconds=90):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            value = self.status()
            if value and value.get("presented") and value["presented"] != after:
                require(
                    value["renderer"] == str(keg / "libexec/bin/xplanet2"),
                    f"desktop uses {value['renderer']}",
                )
                require(not value.get("issue"), f"desktop reports {value.get('issue')}")
                return value
            time.sleep(2)
        print((self.root / "logs/xplanet-error.log").read_text()[-4000:])
        raise SystemExit("FAILED: the desktop presented no new frame")

    def head(self):
        return run("git", "-C", self.root, "rev-parse", "HEAD")

    def require_untouched(self, label, *, pid=True):
        require(self.snapshot() == self.before, f"{label}: scene, receipt or old keg changed")
        output = run(self.old / "bin/xplanet2", self.protocol(), "verify", self.root)
        require(output == str(self.root / "config/applied.toml"), f"{label}: receipt is stale")
        if pid:
            value = self.status()
            require(value and value["pid"] == self.first["pid"], f"{label}: desktop was replaced")
            require(not value.get("issue"), f"{label}: desktop reports {value.get('issue')}")
        print(f"PASS: {label}", flush=True)

    def protocol(self):
        return (
            "--toml-handoff-v2"
            if json.loads(self.selector.read_bytes())["schema"] == 4
            else "--toml-handoff-v1"
        )

    def require_old_package(self, label, head):
        require(self.opt.resolve() == self.old, f"{label}: opt moved")
        require(
            self.linked.resolve() == self.old / "libexec/bin/xplanet2", f"{label}: not relinked"
        )
        require(self.head() == head, f"{label}: launcher was not restored")
        self.require_untouched(label)

    def formula(self, message, *, broken=False, broken_after_link=False):
        path = self.tap_work / "xplanet2.rb"
        source = self.options.new_source.resolve()
        text = run("git", "-C", self.tap_work, "show", f"{self.options.old_tap}:xplanet2.rb") + "\n"
        text = re.sub(r'^  url ".*"$', f'  url "file://{source}"', text, flags=re.M)
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        text = re.sub(r'^  sha256 ".*"$', f'  sha256 "{digest}"', text, flags=re.M)
        text = re.sub(
            r'^  version ".*"$', f'  version "{self.options.new_version}"', text, flags=re.M
        )
        if broken:
            text = text.replace(
                "  def install\n", '  def install\n    odie "deliberate build failure"\n'
            )
        if broken_after_link:
            text = text.replace("  license ", "  revision 1\n  license ", 1).replace(
                "  test do\n",
                '  def post_install\n    odie "deliberate late failure"\n  end\n\n  test do\n',
            )
        path.write_text(text)
        self.publish(self.tap_work, self.tap, message)

    def cancel_update(self):
        log = self.work / "cancel.log"
        with log.open("w") as output:
            process = subprocess.Popen(
                [str(self.xp), "update", "--keep-options"],
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            # Homebrew removes the public link just before it starts building.
            deadline = time.monotonic() + 600
            while self.linked.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.2)
            unlinked = not self.linked.exists()
            time.sleep(10)
            os.killpg(process.pid, signal.SIGINT)
            code = process.wait(timeout=300)
        print(log.read_text()[-6000:], flush=True)
        require(unlinked, "the update was not interrupted during a build")
        require(code == 130, f"cancelled update returned {code}")

    def run_all(self):
        self.refuse_a_used_mac()
        self.prepare()
        old_head = self.head()

        # The published launcher cannot use the new code until it is updated.
        self.formula("Broken newer formula", broken=True)
        run(
            "git", "-C", self.launcher_work, "checkout", "-q", "--detach", self.options.new_launcher
        )
        run("git", "-C", self.launcher_work, "push", "-q", self.launcher, "HEAD:refs/heads/main")
        output = run(self.xp, "update", "--keep-options", ok=False)
        require("a TOML Configurator scene is selected" in output, "old launcher did not refuse")
        self.require_old_package("published launcher refuses and changes nothing", old_head)

        run("git", "-C", self.root, "pull", "-q", "--ff-only")
        new_head = self.head()
        run(self.xp, "render")
        self.require_old_package("launcher-only fast-forward keeps the applied scene", new_head)

        # Give the update a launcher commit of its own, so rollback is exercised.
        self.publish(self.launcher_work, self.launcher, "Later launcher commit")
        run(self.xp, "update", "--keep-options", ok=False)
        self.require_old_package("failed build restores launcher, links and scene", new_head)
        self.require_reference(self.old, self.other)

        self.formula("Newer formula")
        self.cancel_update()
        self.require_old_package("cancelled build restores launcher, links and scene", new_head)

        run(self.xp, "update", "--keep-options")
        new = self.opt.resolve()
        require(new != self.old and new.name == self.options.new_version, "no version upgrade")
        require(self.head() != new_head, "launcher was not advanced")
        self.require_untouched("upgrade keeps the old keg, receipt and running desktop")
        self.require_reference(self.old, self.other)

        run("brew", "cleanup", "xplanet2")
        self.require_untouched("brew cleanup keeps the old keg")
        run(self.xp, "restart", ok=False)
        run(self.xp, "render", ok=False)
        self.require_untouched("the new renderer refuses the old review; desktop unchanged")
        seen = self.status()["presented"]
        self.wait_for_frame(self.old, after=seen, seconds=330)
        self.require_untouched("the old desktop still refreshes after the upgrade")

        # Rollback before Apply: the old receipt is still valid for the old keg.
        policy = self.root / "config/launcher.toml"
        default = policy.read_text()
        policy.write_text(default + f'[renderer]\npath = "{self.old}/bin/xplanet2"\n')
        run(self.xp, "restart")
        self.wait_for_frame(self.old)
        self.require_untouched("rollback runs the old keg with its original receipt", pid=False)
        policy.write_text(default)

        self.apply(self.selection_id())
        rolled_back = self.status()
        require(rolled_back["renderer"].startswith(str(self.old)), "Apply replaced the desktop")
        run(self.xp, "restart")
        replaced = self.wait_for_frame(new)
        require(replaced["pid"] != rolled_back["pid"], "restart kept the old process")
        run(self.xp, "render")
        print("PASS: explicit Apply and restart move the desktop to the new renderer")

        policy.write_text(default + f'[renderer]\npath = "{self.old}/bin/xplanet2"\n')
        self.apply(self.selection_id())
        run(self.xp, "restart")
        self.wait_for_frame(self.old)
        print("PASS: rollback after Apply works with a fresh review")

        # A failure after Homebrew has linked the next version undoes nothing,
        # but still keeps the applied scene, its keg and the running desktop.
        policy.write_text(default)
        self.apply(self.selection_id())
        run(self.xp, "restart")
        self.first = self.wait_for_frame(new)
        self.old = new
        self.kept = [self.selector, self.root / "config/applied.toml"] + [
            new / path
            for path in (
                "INSTALL_RECEIPT.json",
                "libexec/bin/xplanet2",
                "libexec/bin/xplanet-desktop",
            )
        ]
        self.before = self.snapshot()
        self.formula("Formula that fails after linking", broken_after_link=True)
        output = run(self.xp, "update", "--keep-options", ok=False)
        require(self.opt.resolve().name == f"{self.options.new_version}_1", "no late failure")
        require("Homebrew no longer links that version" in output, "late failure not explained")
        self.require_reference(new)
        run("brew", "cleanup", "xplanet2")
        self.require_untouched("failure after linking keeps scene, old keg and desktop")
        run(self.xp, "update", "--keep-options")
        self.require_untouched("a second update accepts the linked version")
        run(self.xp, "stop")
        print("ALL PASSED")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disposable-mac", action="store_true", required=True)
    parser.add_argument(
        "--work", type=Path, required=True, help="new directory for the mirrors and checkout"
    )
    parser.add_argument(
        "--launcher", required=True, help="Git repository with both launcher commits"
    )
    parser.add_argument("--old-launcher", default="v2.2.4")
    parser.add_argument("--new-launcher", required=True)
    parser.add_argument("--tap", default="https://github.com/blogabe/homebrew-xplanet")
    parser.add_argument("--old-tap", default="4f6af37", help="tap commit with the 2.2.4 formula")
    parser.add_argument("--new-source", type=Path, required=True, help="candidate source archive")
    parser.add_argument("--new-version", required=True)
    Rehearsal(parser.parse_args()).run_all()


if __name__ == "__main__":
    main()
