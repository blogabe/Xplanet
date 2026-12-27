"""Native dependency manifests can bind contained aliases, including absent leaves."""

import unittest
from configurator.native_dependencies import validate_report
from tests.configurator.test_native_dependencies import report, row


class AliasValidationTests(unittest.TestCase):
    def test_present_and_optional_absent_project_aliases_bind_distinct_targets(self):
        present = row("layers.markers", "markers/linked", b"marker", resolved_path="archive/marker")
        absent = row("layers.optional_markers", "markers/late", None, resolved_path="archive/late")
        self.assertEqual(validate_report(report([present, absent]))["entries"], [present, absent])
        changed = dict(absent, resolved_path="new-archive/late")
        self.assertNotEqual(
            validate_report(report([present, changed]))["sha256"],
            validate_report(report([present, absent]))["sha256"],
        )

    def test_bad_scope_or_conflicting_target_refused(self):
        existing = row(
            "layers.markers", "markers/linked", b"marker", resolved_path="archive/marker"
        )
        for entry in (
            row(
                "marker.font",
                "fonts/link.ttf",
                b"font",
                scope="installed",
                resolved_path="fonts/other.ttf",
            ),
            row("layers.markers", "markers/escape", b"marker", resolved_path="../escape"),
            row("layers.markers", "markers/same", b"marker", resolved_path="markers/same"),
            row("layers.optional_markers", "markers/other", None, resolved_path="archive/marker"),
            row("layers.markers", "markers/other", b"wrong", resolved_path="archive/marker"),
        ):
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                validate_report(report([existing, entry]))

    def test_shared_runtime_prefixes_are_literal_and_case_insensitive(self):
        from configurator.replay_bundle import is_live_asset

        for path in (
            "runtime/actual",
            "CACHE/generated",
            "logs",
            "live/asset",
            "markers/storm",
            "markers/storm-forecast",
            "images/clouds.jpg",
        ):
            self.assertTrue(is_live_asset(path), path)
        for path in (
            "runtime-old/archived",
            "archives/live/old",
            "markers/stormhouse",
            "images/cloudscape.png",
            "logbook/old",
        ):
            self.assertFalse(is_live_asset(path), path)
