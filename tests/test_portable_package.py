"""Exercise the same builder and verifier against small, committed fixtures."""
import hashlib
import importlib.util
from pathlib import Path
import tarfile
import tempfile
import types
import unittest

from .support import PROJECT

SPEC = importlib.util.spec_from_file_location("portable", PROJECT / "scripts/assemble-portable.py")
PORTABLE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PORTABLE)
RENDERER = "a" * 40
FEATURES = "png-codec,toml-runtime,jpeg-turbo-codec,freetype-text,tiff-codec,gif-codec,pnm-codec,cspice"


class PortablePackageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.repo = self.base / "launcher"
        self.repo.mkdir()
        self.git("init", "-q")
        for name in PORTABLE.REQUIRED:
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name + "\n")
        (self.repo / "config/xplanet.example.toml").write_text(
            'schema_version = 1\n# palette = "share/xplanet/rgb.txt"\n')
        self.extra = "maps/planet.png"
        (self.repo / self.extra).write_text("tracked extra map\n")
        self.git("add", ".")
        self.git("-c", "user.email=fixture@example.invalid", "-c", "user.name=Fixture",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")
        self.revision = self.git("rev-parse", "HEAD")
        self.tree = self.git("rev-parse", "HEAD^{tree}")
        # Neither alternate worktree bytes nor untracked files are valid inputs.
        (self.repo / self.extra).write_text("dirty worktree\n")
        (self.repo / "maps/local.png").write_text("do not include\n")

    def git(self, *args):
        return PORTABLE.git(self.repo, *args).decode().strip()

    def recipe(self, target):
        stage = self.base / f"renderer-{target}"
        stage.mkdir()
        for name in PORTABLE.renderer_entries(target):
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name + "\n")
        (stage / "PACKAGE-PINS").write_text(
            f"identity=2.2.1\nlauncher={self.revision}\nlauncher_tree={self.tree}\n"
            f"renderer_release_commit={RENDERER}\nfeatures={FEATURES}\n")
        ext = ".zip" if target.startswith("windows") else ".tar.gz"
        archive = stage.with_name(stage.name + ext)
        PORTABLE.write_archive(archive, stage)
        return types.SimpleNamespace(
            repo=self.repo, launcher=self.revision, renderer=RENDERER, target=target,
            archive=archive, input_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
            output=self.base / f"xplanet-2.2.1-{target}{ext}")

    def test_all_six_formats_bundle_same_committed_maps_and_palette(self):
        for target in PORTABLE.TARGETS:
            with self.subTest(target=target):
                recipe = self.recipe(target)
                _, maps = PORTABLE.build(recipe)
                self.assertEqual(maps, 42)
                extracted = self.base / f"extracted-{target}"
                PORTABLE.unpack(recipe.output, extracted)
                self.assertEqual((extracted / self.extra).read_text(), "tracked extra map\n")
                self.assertFalse((extracted / "maps/local.png").exists())
                self.assertIn('\npalette = "share/xplanet/rgb.txt"',
                              (extracted / "config/xplanet.toml").read_text())
                self.assertEqual((extracted / "bin/xp").exists(), not target.startswith("windows"))
                with self.assertRaises(FileExistsError):
                    PORTABLE.build(recipe)

    def test_archive_with_regenerated_manifest_cannot_hide_missing_map(self):
        recipe = self.recipe("linux-x64")
        PORTABLE.build(recipe)
        root = self.base / "rebuilt" / "xplanet-2.2.1-linux-x64"
        PORTABLE.unpack(recipe.output, root)
        (root / self.extra).unlink()
        manifest = root / "SHA256SUMS"
        manifest.write_text("".join(line for line in manifest.read_text().splitlines(True)
                                    if not line.endswith(f"  {self.extra}\n")))
        broken = self.base / "missing-map.tar.gz"
        PORTABLE.write_archive(broken, root)
        with self.assertRaisesRegex(ValueError, "missing packaged files"):
            PORTABLE.verify(broken, self.repo, self.revision, RENDERER, "linux-x64")

    def test_input_must_match_external_hash_and_launcher_pin(self):
        recipe = self.recipe("linux-x64")
        sha = recipe.input_sha256
        recipe.input_sha256 = "0" * 64
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            PORTABLE.build(recipe)
        recipe.input_sha256 = sha
        recipe.renderer = "b" * 40
        with self.assertRaisesRegex(ValueError, "renderer commit pin mismatch"):
            PORTABLE.build(recipe)
        self.assertFalse(recipe.output.exists())

    def test_reject_link_member(self):
        archive = self.base / "linked.tar.gz"
        with tarfile.open(archive, "w:gz") as out:
            entry = tarfile.TarInfo("root/maps")
            entry.type = tarfile.SYMTYPE
            entry.linkname = "outside"
            out.addfile(entry)
        with self.assertRaisesRegex(ValueError, "special archive member"):
            PORTABLE.unpack(archive, self.base / "extract")
