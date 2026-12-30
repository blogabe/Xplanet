"""Offline producer fixtures exercise the v2 discovery contract."""

from dataclasses import replace
from hashlib import sha256
import json
import os
import subprocess
import sys
from unittest.mock import patch

from totalmarker import layer_inventory as catalog
from totalmarker.config import QUAKE_CLUSTER_MARKER
from totalmarker.features import aurora, clouds, eclipse, norad, quake, storm, volcano
from totalmarker.http import Fetcher, Response
from totalmarker.paths import RootFS
from totalmarker.state import json_bytes

from .support import PROJECT, Sandbox, ScriptedTransport, image_response
from .test_aurora import NOW as AURORA_NOW, data as aurora_data
from .test_eclipse import TOTAL, TOTAL_URL
from .test_health import snapshot
from .test_norad import EPOCH, SAMPLE
from .test_quake import NOW, feature, feed, response
from .test_storm_worldwide_empty import AT, FIXTURE, ReceiptPacket
from .test_volcano import cap_response


class LayerInventoryTests(Sandbox):
    def rows(self, settings, now=NOW):
        with (
            patch("totalmarker.http.HTTPTransport.request", side_effect=AssertionError("fetch")),
            patch.object(RootFS, "write", side_effect=AssertionError("write")),
            patch.object(RootFS, "lock", side_effect=AssertionError("lock")),
        ):
            report = catalog.inspect(self.root, settings, now=now)
        json.dumps(report, allow_nan=False)
        self.assertEqual((report["schema"], report["version"]), ("xplanet.layer-inventory", 1))
        self.assertTrue(all(row["body"] == "earth" for row in report["layers"]))
        return {row["id"]: row for row in report["layers"]}

    def publish_quake(self, settings, *features, now=NOW, body=None):
        payload = feed(*features, generated=now * 1000) if body is None else body
        return quake.run(
            self.fs, settings, now=now, fetcher=Fetcher(ScriptedTransport(response(payload)))
        )

    def test_empty_missing_disabled_and_stale_are_independent(self):
        settings = self.config()
        initial = self.rows(settings)
        self.assertEqual(initial["quake"]["availability"], "missing")
        self.assertEqual(initial["quake-clusters"]["availability"], "disabled")
        self.assertEqual(initial["norad"]["availability"], "disabled")
        self.assertEqual(initial["aurora"]["availability"], "disabled")
        self.assertEqual(self.publish_quake(settings).count, 0)
        current = self.rows(settings)["quake"]
        self.assertEqual(
            (current["availability"], current["freshness"]), ("valid-empty", "current")
        )
        self.assertEqual(current["count"], 0)
        self.assertEqual(current["provenance"]["source_at"], NOW)
        self.assertEqual(
            current["assets"][0]["sha256"], sha256(self.fs.read(settings.quake.marker)).hexdigest()
        )
        later = self.rows(settings, NOW + 2 * settings.quake.interval + 1)["quake"]
        self.assertEqual((later["availability"], later["freshness"]), ("valid-empty", "stale"))
        self.assertTrue(later["retained"])

    def test_failure_retains_bytes_and_valid_age_without_becoming_empty(self):
        settings = self.toml_config("[quake]\ncheck_interval_minutes = 0\n")
        self.assertEqual(self.publish_quake(settings, feature()).count, 1)
        self.assertEqual(self.publish_quake(settings, body=b"{}", now=NOW + 1).outcome, "failed")
        row = self.rows(settings, NOW + 1)["quake"]
        self.assertEqual(
            (row["availability"], row["freshness"], row["count"]), ("verified", "current", 1)
        )
        self.assertEqual(row["refresh_outcome"], "failed")
        self.assertTrue(row["retained"])

    def test_changed_bytes_and_unmanaged_zero_length_file_not_empty(self):
        settings = self.config()
        self.fs.write(settings.quake.marker, b"")
        row = self.rows(settings)["quake"]
        self.assertEqual(row["availability"], "unverified")
        self.assertIsNone(row["count"])
        self.publish_quake(settings)
        self.fs.write(settings.quake.marker, b"hand-edited")
        row = self.rows(settings)["quake"]
        self.assertEqual(row["availability"], "unverified")
        self.assertEqual(row["assets"][0]["verification"], "mismatch")
        self.assertIsNone(row["count"])

    def test_changed_quake_configuration_never_borrows_freshness(self):
        settings = self.config()
        self.publish_quake(settings)
        changed = replace(settings, quake=replace(settings.quake, minimum=7.0))
        row = self.rows(changed)["quake"]
        self.assertEqual((row["availability"], row["freshness"]), ("valid-empty", "unknown"))

    def test_catalog_includes_cluster_sprites_without_borrowing_freshness_on_cluster_warning(self):
        settings = self.toml_config("[quake]\nclusters_enabled = true\nminimum_magnitude = 5.0\n")
        result = self.publish_quake(settings, feature("a", 4.5), feature("b", 3), feature("c", 3))
        self.assertEqual((result.count, result.cluster_count), (0, 1))
        rows = self.rows(settings)
        cluster = rows["quake-clusters"]
        self.assertEqual(
            (cluster["count"], cluster["availability"], cluster["freshness"]),
            (1, "verified", "current"),
        )
        self.assertEqual(cluster["assets"][0]["path"], QUAKE_CLUSTER_MARKER)
        sprite = cluster["assets"][1]
        self.assertEqual((sprite["role"], sprite["verification"]), ("sprite", "verified"))
        state = self.read_state(settings)
        state["products"]["quake"].update(cluster_pending=True, cluster_warning="test warning")
        self.fs.write(settings.state, json_bytes(state))
        rows = self.rows(settings)
        self.assertEqual(rows["quake"]["freshness"], "current")
        self.assertEqual(rows["quake-clusters"]["freshness"], "unknown")
        self.assertEqual(rows["quake-clusters"]["layer_refresh"], "degraded")
        self.fs.unlink(sprite["path"])
        self.assertEqual(self.rows(settings)["quake-clusters"]["availability"], "missing")

    def test_actual_pair_and_phase_semantics_from_retained_storm_and_eclipse(self):
        settings = self.config("StormCheckIntervalSeconds=0\n")
        result = storm.run(self.fs, settings, now=AT, fetcher=ReceiptPacket(FIXTURE))
        self.assertEqual(result.outcome, "changed")
        row = self.rows(settings, AT)["storm"]
        self.assertEqual(row["availability"], "verified")
        self.assertEqual([item["role"] for item in row["assets"]], ["markers", "arcs"])
        pending = settings.storm.journal
        self.fs.write(pending, b"do not replay or delete")
        self.assertEqual(self.rows(settings, AT)["storm"]["availability"], "updating")
        self.assertEqual(self.fs.read(pending), b"do not replay or delete")
        self.fs.unlink(pending)  # Fixture-only cleanup before another producer runs.

        settings = self.config(f"EclipseEnabled=On\nEclipsePathURL={TOTAL_URL}\n")
        path = eclipse.parse_path(TOTAL, TOTAL_URL)
        beforehand = path.start_at - 7 * 86400
        result = eclipse.run(
            self.fs,
            settings,
            now=beforehand,
            fetcher=Fetcher(ScriptedTransport(Response(200, {}, TOTAL))),
        )
        self.assertEqual(result.outcome, "changed")
        row = self.rows(settings, beforehand)["eclipse"]
        self.assertEqual(row["availability"], "hidden")
        self.assertGreater(row["count"], 0)
        self.assertEqual(row["event"]["phase"], "upcoming")
        self.assertEqual(row["freshness"], "unknown")

    def test_product_clock_and_provenance_use_existing_receipts(self):
        settings = self.config("VolcanoCheckIntervalSeconds=0\n")
        self.assertEqual(
            volcano.run(
                self.fs, settings, now=NOW, fetcher=Fetcher(ScriptedTransport(cap_response()))
            ).outcome,
            "changed",
        )
        row = self.rows(settings)["volcano"]
        self.assertEqual(row["freshness"], "current")
        self.assertEqual(row["provenance"]["coverage"]["report_period_end"], "2023-11-08")
        settings = self.toml_config('[norad]\nenabled=true\ncatalog_ids="25544"\n')
        result = norad.run(
            self.fs,
            settings,
            now=EPOCH + 5,
            fetcher=Fetcher(ScriptedTransport(Response(200, {}, SAMPLE))),
        )
        self.assertEqual(result.outcome, "changed")
        row = self.rows(settings, EPOCH + 5)["norad"]
        self.assertEqual((row["availability"], row["freshness"]), ("verified", "current"))
        self.assertEqual([item["role"] for item in row["assets"]], ["satellites", "tle"])

    def test_cloud_mtime_not_substituted_for_provider_time_and_aurora_expiry(self):
        settings = self.config()
        clouds.run(self.fs, settings, now=NOW, fetcher=Fetcher(ScriptedTransport(image_response())))
        row = self.rows(settings)["clouds"]
        self.assertEqual((row["availability"], row["freshness"]), ("verified", "current"))
        self.assertEqual(row["provenance"]["source_at"], NOW)
        os.utime(self.root / settings.image, (NOW + 40, NOW + 40))
        self.assertEqual(self.rows(settings)["clouds"]["provenance"]["source_at"], NOW)

        settings = self.toml_config("[aurora]\nenabled=true\n")
        frame_response = Response(200, {}, json.dumps(aurora_data()).encode())
        aurora.run(
            self.fs,
            settings,
            now=AURORA_NOW,
            overlay_only=True,
            fetcher=Fetcher(ScriptedTransport(frame_response)),
        )
        row = self.rows(settings, AURORA_NOW)["aurora"]
        self.assertEqual((row["availability"], row["freshness"]), ("verified", "current"))
        expiry = row["provenance"]["expires_at"]
        self.assertEqual(self.rows(settings, expiry)["aurora"]["freshness"], "stale")

    def test_changed_receipt_is_not_advertised(self):
        settings = self.config()
        self.publish_quake(settings)
        original = catalog.load_state

        def changed(fs, path):
            value = original(fs, path)
            if fake_load.call_count == 2:
                value["products"]["quake"]["count"] = 1
            return value

        with patch.object(catalog, "load_state", side_effect=changed) as fake_load:
            row = self.rows(settings)["quake"]
        self.assertEqual(row["availability"], "updating")
        self.assertEqual(row["assets"], [])

    def test_external_symlink_and_fifo_are_never_followed_or_blocking(self):
        settings = self.config()
        out = self.root / settings.quake.marker
        out.parent.mkdir()
        external = self.base / "outside"
        external.write_text("private")
        out.symlink_to(external)
        row = self.rows(settings)["quake"]
        self.assertEqual(row["availability"], "unreadable")
        self.assertIsNone(row["assets"][0]["sha256"])
        out.unlink()
        os.mkfifo(out)
        row = self.rows(settings)["quake"]
        self.assertEqual(row["availability"], "unreadable")

    def test_cli_passive_and_never_includes_absolute_paths_or_configured_urls(self):
        settings = self.config()
        self.publish_quake(settings, feature())
        before = snapshot(self.root)
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "totalmarker.layer_inventory",
                "--root",
                self.root,
                "--config",
                "config.toml",
                "--at",
                str(NOW),
            ],
            cwd=PROJECT,
            env=dict(os.environ, PYTHONPATH=str(PROJECT / "scripts")),
            text=True,
            capture_output=True,
            check=True,
            timeout=10,
        )
        report = json.loads(result.stdout)
        self.assertEqual(snapshot(self.root), before)
        self.assertNotIn(str(self.root), result.stdout)
        self.assertNotIn("cloud.example.invalid", result.stdout)
        self.assertNotIn("https://", result.stdout)
        quake_row = next(row for row in report["layers"] if row["id"] == "quake")
        self.assertEqual(quake_row["assets"][0]["path"], settings.quake.marker)
        self.assertEqual(result.stderr, "")
