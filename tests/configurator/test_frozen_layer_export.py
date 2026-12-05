"""The layer-inventory bridge uses only synthetic local publication receipts."""

from contextlib import redirect_stderr
from io import StringIO
import json
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from configurator import frozen_layer_export as export
from configurator.observation_capture import FrozenObservations
from totalmarker.quake_geojson import render_marker as quake_marker

from tests.configurator.support_observations import ObservationCaptureFixture, icon


class FrozenLayerExportTests(ObservationCaptureFixture, unittest.TestCase):
    def test_explicit_selection_reuses_manifests_and_preserves_provenance(self):
        self.state["products"]["quake"]["count"] = 1
        self.save_state()
        source = self.inventory()
        with patch("totalmarker.http.Fetcher.fetch", side_effect=AssertionError("network")):
            result = export.capture_selection(self.root, ("storm", "quake"), now=1700000100)
        data = dict(result.files())
        self.assertEqual(self.inventory(), source)
        self.assertEqual(FrozenObservations.from_files(data), result.observations)
        report = json.loads(data[export.INVENTORY])
        self.assertEqual((report["schema"], report["version"]), ("xplanet.layer-inventory", 1))
        quake, storm = report["layers"]
        self.assertEqual((quake["id"], quake["kind"], quake["body"]), ("quake", "markers", "earth"))
        self.assertEqual(quake["provenance"]["source_at"], 1699999950)
        self.assertEqual(quake["provenance"]["provider"], "usgs")
        self.assertEqual(storm["freshness"], "current")
        for row in (quake, storm):
            self.assertEqual(row["availability"], "verified")
            for asset in row["assets"]:
                self.assertIsNone(asset["path"])
            self.assertEqual(
                row["assets"][0]["sha256"],
                result.observations.metadata["products"][row["id"]]["source_marker_sha256"],
            )
        self.assertIn("observed-storm.arcs", data)
        self.assertNotIn("observed-volcano.markers", data)

    def test_retained_stale_empty_and_unverified_empty_are_not_equivalent(self):
        self.install("quake", quake_marker(b"\n", 1700000000))
        self.state["products"]["quake"]["count"] = 0
        self.state["products"]["quake"]["last_outcome"] = "failed"
        self.save_state()
        with self.assertRaisesRegex(export.CaptureError, "stale"):
            export.capture_selection(self.root, ("quake", "storm"), now=1700007200)
        result = export.capture_selection(
            self.root, ("quake", "storm"), now=1700007200, allow_stale=True
        )
        quake, storm = json.loads(result.inventory)["layers"]
        self.assertEqual(quake["availability"], "valid-empty")
        self.assertTrue(quake["retained"])
        self.assertEqual(quake["refresh_outcome"], "failed")
        self.assertEqual(storm["freshness"], "stale")
        self.assertTrue(storm["retained"])
        self.assertEqual(storm["provenance"]["source_at"], 1699999900)
        self.assertEqual(
            dict(result.files())["observed-quake.markers"].splitlines(),
            [b"# Frozen TotalMarker quake markers v1"],
        )
        (self.root / "markers" / "quake").write_bytes(b"")
        with self.assertRaisesRegex(export.CaptureError, "no eligible verified"):
            export.capture_selection(self.root, ("quake",), now=1700007200, allow_stale=True)

    def test_selection_mismatches_unsafe_dependencies_and_pending_state_refuse(self):
        for selection in ((), ("quake", "quake"), ("clouds",), ("quake-clusters",)):
            with (
                self.subTest(selection=selection),
                self.assertRaisesRegex(export.CaptureError, "explicit"),
            ):
                export.capture_selection(self.root, selection, now=1700000100)
        (self.root / ".state" / "totalmarker" / "quake-pending.json").touch()
        with self.assertRaises(export.CaptureError):
            export.capture_selection(self.root, ("quake",), now=1700000100)
        (self.root / ".state" / "totalmarker" / "quake-pending.json").unlink()
        self.config.write_text(
            self.config.read_text().replace('image = ""', 'image = "images/icon.png"')
        )
        (self.root / "images/icon.png").write_bytes(icon())
        self.install(
            "quake",
            quake_marker(b'1 2 "Photo" color=Red image=images/icon.png\n', 1700000000),
        )
        self.save_state()
        with self.assertRaisesRegex(export.CaptureError, "Nested marker images"):
            export.capture_selection(self.root, ("quake",), now=1700000100)
        (self.root / "markers" / "quake").unlink()
        (self.root / "markers" / "quake").symlink_to(self.root / "markers" / "volcano")
        with self.assertRaises(export.CaptureError):
            export.capture_selection(self.root, ("quake",), now=1700000100)

    def test_recheck_after_capture_refuses_source_race_and_zero_geometry_mismatch(self):
        capture_existing = export.capture_existing

        def mutate(*args, **kwargs):
            result = capture_existing(*args, **kwargs)
            (self.root / "arcs" / "storm").write_bytes(b"changed after capture")
            return result

        with (
            patch.object(export, "capture_existing", side_effect=mutate),
            self.assertRaisesRegex(export.CaptureRace, "changed across inventory"),
        ):
            export.capture_selection(self.root, ("storm",), now=1700000100)
        self.state["products"]["quake"]["count"] = 0
        self.save_state()
        with self.assertRaisesRegex(export.CaptureError, "zero count"):
            export.capture_selection(self.root, ("quake",), now=1700000100)

    def test_cli_exports_private_fresh_directory_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp).resolve() / "snapshot"
            args = [
                "--root",
                str(self.root),
                "--layer",
                "quake",
                "--output",
                str(output),
                "--at",
                "1700000100",
            ]
            self.assertEqual(export.main(args), 0)
            self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o700)
            self.assertTrue(all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in output.iterdir()))
            before = {p.name: p.read_bytes() for p in output.iterdir()}
            with redirect_stderr(StringIO()):
                self.assertEqual(export.main(args), 2)
                self.assertEqual(
                    export.main(args + ["--output", str(self.root / "not-created")]), 2
                )
            self.assertEqual({p.name: p.read_bytes() for p in output.iterdir()}, before)
            self.assertFalse((self.root / "not-created").exists())


if __name__ == "__main__":
    unittest.main()
