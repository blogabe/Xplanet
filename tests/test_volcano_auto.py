"""CAP-only behavior and safe retirement of the legacy HTML provider."""
from dataclasses import replace

from totalmarker.config import VolcanoOptions
from totalmarker.errors import ConfigError
from totalmarker.features.volcano import _source_key, run, source_urls
from totalmarker.http import Fetcher, Response
from totalmarker.state import json_bytes
from .support import Sandbox, ScriptedTransport
from .test_volcano import NOW, cap_response, synthetic_info


CAP_URL = VolcanoOptions.url
CAP = synthetic_info()


class RetiredVolcanoSourceTests(Sandbox):
    def auto(self):
        return self.toml_config('[volcano]\nprovider = "auto"\ncheck_interval_hours = 0\n')

    def run_with(self, settings, transport, now=NOW):
        return run(self.fs, settings, fetcher=Fetcher(transport), now=now)

    def test_legacy_auto_uses_only_cap(self):
        settings = self.auto()
        self.assertEqual(settings.volcano.provider, "cap")
        transport = ScriptedTransport(cap_response(CAP))
        result = self.run_with(settings, transport)
        self.assertEqual((result.outcome, result.provider), ("changed", "cap"))
        self.assertEqual([url for url, _ in transport.calls], [CAP_URL])
        self.assertEqual(source_urls(settings.volcano), [CAP_URL])

    def test_access_or_content_failure_never_attempts_html(self):
        settings = self.auto()
        good = ScriptedTransport(cap_response(CAP, etag='"cap"'))
        self.assertEqual(self.run_with(settings, good).outcome, "changed")
        markers = self.fs.read(settings.volcano.marker)
        for response in (
            Response(401, {}), Response(403, {}), Response(429, {}),
            Response(503, {}), cap_response(b"invalid XML"),
            Response(200, {"content-type": "text/html"}, b"<html/>"),
            cap_response(synthetic_info(period="26 October-1 November 2023")),
        ):
            with self.subTest(response=response.status):
                transport = ScriptedTransport(response)
                result = self.run_with(settings, transport, NOW + 1)
                self.assertEqual((result.outcome, result.successful_at), ("failed", NOW))
                self.assertEqual([url for url, _ in transport.calls], [CAP_URL])
                self.assertEqual(transport.calls[0][1]["If-None-Match"], '"cap"')
                self.assertEqual(self.fs.read(settings.volcano.marker), markers)
                if response.body and b"26 October" in response.body:
                    self.assertIn("older than", result.message)

    def test_legacy_auto_state_revalidates_without_losing_markers(self):
        settings = self.auto()
        self.run_with(settings, ScriptedTransport(cap_response(CAP, etag='"cap"')))
        markers = self.fs.read(settings.volcano.marker)
        state = self.read_state(settings)
        record = state["products"]["volcano"]
        record["source_key"] = _source_key(self.fs, replace(settings.volcano, provider="auto"))
        self.fs.write(settings.state, json_bytes(state))
        rejected = ScriptedTransport(Response(403, {}))
        result = self.run_with(settings, rejected, NOW + 1)
        self.assertEqual((result.outcome, result.successful_at), ("failed", NOW))
        self.assertEqual([url for url, _ in rejected.calls], [CAP_URL])
        self.assertNotIn("If-None-Match", rejected.calls[0][1])
        self.assertEqual(self.fs.read(settings.volcano.marker), markers)
        recover = ScriptedTransport(cap_response(CAP, etag='"new"'))
        result = self.run_with(settings, recover, NOW + 2)
        self.assertEqual((result.outcome, result.provider), ("unchanged", "cap"))
        self.assertEqual(self.fs.read(settings.volcano.marker), markers)

    def test_legacy_html_state_cannot_provide_cap_validators_or_cache(self):
        settings = self.toml_config('[volcano]\nprovider = "cap"\ncheck_interval_hours = 24\n')
        self.run_with(settings, ScriptedTransport(cap_response(CAP, etag='"cap"')))
        markers = self.fs.read(settings.volcano.marker)
        state = self.read_state(settings)
        record = state["products"]["volcano"]
        # Even a coincidentally matching source key cannot make this a CAP cache.
        record.update(provider="weekly_html", etag='"html"', last_modified="Wed, 08 Nov 2023 00:00:00 GMT")
        self.fs.write(settings.state, json_bytes(state))
        failed = ScriptedTransport(Response(304, {}))
        result = self.run_with(settings, failed, NOW + 1)
        self.assertEqual((result.outcome, result.successful_at), ("failed", NOW))
        self.assertEqual([url for url, _ in failed.calls], [CAP_URL])
        self.assertNotIn("If-None-Match", failed.calls[0][1])
        self.assertNotIn("If-Modified-Since", failed.calls[0][1])
        self.assertEqual(self.fs.read(settings.volcano.marker), markers)
        recovered = ScriptedTransport(cap_response(CAP, etag='"new"'))
        result = self.run_with(settings, recovered, NOW + 2)
        self.assertEqual((result.outcome, result.provider), ("unchanged", "cap"))
        self.assertEqual(self.fs.read(settings.volcano.marker), markers)
        self.assertEqual(self.read_state(settings)["products"]["volcano"]["provider"], "cap")

    def test_explicit_html_refused_and_legacy_auto_is_compatible(self):
        for text in ('[volcano]\nprovider = "weekly_html"\n',
                     '[volcano]\nprovider = "weekly_html"\nenabled = false\n'):
            with self.subTest(text=text), self.assertRaisesRegex(ConfigError, "weekly_html was retired"):
                self.toml_config(text)
        settings = self.toml_config('[volcano]\nprovider = "auto"\nenabled = false\n')
        transport = ScriptedTransport()
        self.assertEqual(self.run_with(settings, transport).outcome, "disabled")
        self.assertEqual(transport.calls, [])
        self.assertEqual(source_urls(settings.volcano), [])
        with self.assertRaisesRegex(ConfigError, "custom volcano URL"):
            self.toml_config('[volcano]\nprovider = "auto"\nurl = "https://custom.test/report"\n')
        explicit = self.toml_config('[volcano]\nprovider = "cap"\nurl = "https://custom.test/report"\n')
        self.assertEqual(source_urls(explicit.volcano), ["https://custom.test/report"])
