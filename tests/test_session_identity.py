"""Verify session provenance without a desktop or actual package changes."""

import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path

from .support import PROJECT


class SessionIdentityTests(unittest.TestCase):
    launcher = "a" * 40
    renderer = "b" * 40

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for directory in ("bin", "scripts"):
            (self.root / directory).mkdir()
        self.binary = self.root / "bin/xplanet2"
        self.binary.write_bytes(b"renderer")
        (self.root / "scripts/xplanet.sh").write_bytes(b"launcher")
        (self.root / "PACKAGE-PINS").write_text(
            f"launcher={self.launcher}\nrenderer_release_commit={self.renderer}\nidentity=2.2.2\n"
        )
        members = ["PACKAGE-PINS", "bin/xplanet2", "scripts/xplanet.sh"]
        (self.root / "SHA256SUMS").write_text("".join(
            f"{hashlib.sha256((self.root / path).read_bytes()).hexdigest()}  {path}\n"
            for path in members
        ))

    def identity(self, version="Xplanet 2.2.2 (Rust renderer; TOML runtime)", renderer=None):
        return subprocess.run(
            ["/bin/sh", str(PROJECT / "scripts/lib/xplanet/session-identity.sh"),
             str(self.root), str(renderer or self.binary), version],
            check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=8,
        ).stdout

    def test_exact_portable_members_report_commits_and_version_once(self):
        self.assertEqual(
            self.identity().splitlines(),
            [f"Xplanet desktop session: launcher_commit={self.launcher} renderer_version=2.2.2 renderer_commit={self.renderer}"],
        )

    def test_replaced_or_alternate_renderer_does_not_inherit_package_commit(self):
        self.binary.write_text("changed executable")
        self.assertIn("renderer_version=2.2.2 renderer_commit=unknown", self.identity())
        alternate = self.root / "bin/xplanet2-other"
        alternate.write_bytes(b"renderer")
        self.assertIn("renderer_commit=unknown", self.identity(renderer=alternate))

    def test_unrecognized_version_is_unknown_and_raw_text_does_not_leak(self):
        output = self.identity("trace with a path /local/path\nXplanet 2.2.2")
        self.assertNotIn("/local/path", output)
        self.assertIn("renderer_version=unknown renderer_commit=unknown", output)
