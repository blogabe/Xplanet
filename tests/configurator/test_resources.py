"""Binary evidence is explicit, bounded, scoped and never guessed from failure."""

import io, json, os, tempfile, unittest
from pathlib import Path
from configurator.resources import (
    BoundedLog,
    binary_signature,
    capabilities,
    identity,
    verified_identity,
)

VERSION_REPORTS = Path(__file__).with_name("fixtures")


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.binary = self.root / "renderer"
        self.binary.write_bytes(b"fixture")
        self.stamp = identity(self.binary)

    def report(self, raw, code=0):
        return capabilities(self.binary, self.stamp, io.BytesIO(raw), code)

    def test_optional_scene_features_are_fail_closed_without_losing_legacy_report(self):
        report = {
            "schema_version": 1,
            "version": "2.2.4",
            "profile": "toml-runtime",
            "codecs": ["PNG"],
            "tle_catalog_ids": ["Alpha-5"],
            "freetype": False,
            "cspice": {"compiled": False, "version": None},
            "frame_pipe": 1,
            "authored_frame_worker": 1,
            "display_label_scale": 1,
        }
        self.assertEqual(self.report(json.dumps(report).encode()).scene_features, ())
        for invalid in (None, "maps.quality", {}, [], ["future.feature"], [["maps.quality"]]):
            with self.subTest(invalid=invalid):
                r = self.report(json.dumps({**report, "scene_features": invalid}).encode())
                self.assertEqual(r.status, "reported")
                self.assertEqual(r.features, ("PNG",))
                self.assertTrue(r.frame_pipe_v1)
                self.assertEqual(r.scene_features, ())
        # Unknown well-formed or malformed entries never discard a recognized
        # ID, even after 128 entries. Duplicate IDs are benign.
        for entries in (
            [
                "maps.quality",
                1,
                None,
                {"invalid": "id"},
                [],
                "BAD",
                "records.foo-bar",
                "foo:bar",
                "foo.123",
                "a" * 129,
            ],
            ["maps.quality", "maps.quality"],
            ["future.feature"] * 130 + ["maps.quality"],
            ["maps.quality"] * 129,
            ["maps.quality", "system.bodies.*.maps"],
        ):
            with self.subTest(entries=entries):
                supported = self.report(json.dumps({**report, "scene_features": entries}).encode())
                self.assertEqual(supported.status, "reported")
                self.assertEqual(supported.scene_features, ("maps.quality",))
        # The complete machine report, rather than a list entry count, bounds
        # work and memory. A truncated report establishes nothing.
        giant = self.report(
            json.dumps(
                {**report, "scene_features": ["future.feature"] * 3000 + ["maps.quality"]}
            ).encode()
        )
        self.assertNotEqual(giant.status, "reported")
        self.assertEqual(giant.scene_features, ())
        self.assertEqual(
            self.report(
                json.dumps({**report, "scene_features": ["maps.quality"]}).encode(), code=1
            ).scene_features,
            (),
        )

    def test_supported_missing_unknown_and_failed_are_distinct(self):
        good = self.report(
            b"Xplanet 1.3.1\nCompiled with support for:\n\tPNG\n\tJPEG\n\tCSPICE_N0067\n"
        )
        self.assertEqual(good.status, "reported")
        missing = self.report(b"Xplanet 1.3.1\nCompiled with support for:\n\tJPEG\n")
        self.assertEqual(missing.status, "reported")
        self.assertEqual(missing.features, ("JPEG",))
        for raw, code in (
            (b"unknown output", 0),
            (b"Xplanet 1.3.1\nCompiled with support for:\n\tJPEG\n", 1),
            (b"Xplanet 1.3.1\nCompiled with support for:\n PNG\n", 0),
            (b"Xplanet 1.3.1\nCompiled with support for:\n\t\x1b[31mPNG\n", 0),
        ):
            report = self.report(raw, code)
            self.assertNotEqual(report.status, "reported")
            self.assertEqual(report.exit_code, code)
            self.assertEqual(report.features, ())
        self.assertIn("CSPICE_N0067", good.features)

    def test_real_tap_and_candidate_reports_separate_features_from_metadata(self):
        for version in ("1.3.1.225", "1.4.0", "1.6.0", "1.6.0-layer"):
            with self.subTest(version=version):
                raw = (VERSION_REPORTS / f"xplanet-version-{version}.txt").read_bytes()
                report = self.report(raw)
                self.assertEqual(report.status, "reported")
                self.assertTrue({"Mac OS X", "JPEG", "PNG", "TIFF"} <= set(report.features))
                self.assertFalse(any(":" in feature for feature in report.features))
                self.assertEqual(report.raw.encode(), raw)

    def test_frame_pipe_support_is_reported_only_when_unambiguous(self):
        head = b"Xplanet 0.1.0 (Rust renderer)\nCompiled with support for:\n\tPNG\n\tJPEG\n"
        self.assertTrue(self.report(head + b"Frame pipe: 1\n").frame_pipe_v1)
        self.assertFalse(self.report(head).frame_pipe_v1)
        self.assertFalse(self.report(head + b"Frame pipe: 1\nFrame pipe: 1\n").frame_pipe_v1)

    def test_metadata_only_change_is_verified_but_changed_bytes_are_refused(self):
        stamp, digest = binary_signature(self.binary)
        self.binary.chmod(0o700)
        self.assertEqual(verified_identity(self.binary, stamp, digest), identity(self.binary))
        before = self.binary.stat()
        self.binary.write_bytes(b"fixturE")
        os.utime(self.binary, ns=(before.st_atime_ns, before.st_mtime_ns))
        with self.assertRaisesRegex(ValueError, "bytes changed"):
            verified_identity(self.binary, stamp, digest)

    def test_malformed_reports_are_not_confused_with_missing_features(self):
        raw = (VERSION_REPORTS / "xplanet-version-1.6.0.txt").read_bytes()
        for malformed in (
            raw.replace(b"\tPNG", b" PNG"),
            raw.replace(b"\tPNG", b"\t\x1b[31mPNG"),
            raw.replace(b"TLE catalog IDs: Alpha-5", b"incomplete feature report"),
            raw + b"\tPNG\n",
            raw + b"Frame pipe: 999\n",
            raw + b"Frame pipe: 1\nFrame pipe: 1\n",
        ):
            with self.subTest(malformed=malformed):
                report = self.report(malformed)
                self.assertEqual(report.status, "unknown")
                self.assertEqual(report.features, ())

    def test_changed_binary_invalidates_evidence_without_claiming_missing_features(self):
        report = self.report(b"Xplanet 1.3.1\nCompiled with support for:\n\tJPEG\n")
        self.binary.write_bytes(b"new binary")
        self.assertFalse(report.matches(self.binary))

    def test_large_logs_are_drained_and_truncation_cannot_fabricate_full_support(self):
        log = BoundedLog()
        log.feed(b"Xplanet 1.3.1\nCompiled with support for:\n\tJPEG\n")
        for _ in range(200):
            log.feed(b"x" * 65536 + b"\n")
        report = capabilities(self.binary, self.stamp, log, 0)
        self.assertLessEqual(len(log.head) + len(log.tail), 32768)
        self.assertGreater(report.log_bytes, 10_000_000)
        self.assertNotEqual(report.status, "reported")
        self.assertEqual(report.features, ())
