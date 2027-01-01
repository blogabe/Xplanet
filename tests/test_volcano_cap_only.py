"""CAP-only refresh behavior and removed provider setting."""
from totalmarker.config import VolcanoOptions
from totalmarker.errors import ConfigError
from totalmarker.features.quake import run as run_quake
from totalmarker.features.volcano import run, source_urls
from totalmarker.http import Fetcher, Response
from totalmarker.state import json_bytes
from .support import Sandbox, ScriptedTransport
from .test_volcano import NOW, cap_response, synthetic_info
from .test_quake import feature, feed, response as quake_response


CAP_URL = VolcanoOptions.url
CAP = synthetic_info()


class CapOnlyTests(Sandbox):
    def cap(self):
        return self.toml_config('[volcano]\ncheck_interval_hours = 0\n')

    def run_with(self, settings, transport, now=NOW):
        return run(self.fs, settings, fetcher=Fetcher(transport), now=now)

    def test_default_uses_only_cap(self):
        settings = self.cap()
        transport = ScriptedTransport(cap_response(CAP))
        result = self.run_with(settings, transport)
        self.assertEqual((result.outcome, result.provider), ("changed", "cap"))
        self.assertEqual([url for url, _ in transport.calls], [CAP_URL])
        self.assertEqual(source_urls(settings.volcano), [CAP_URL])

    def test_access_or_content_failure_never_attempts_html(self):
        settings = self.cap()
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

    def test_saved_html_provenance_does_not_stop_cap_or_other_products(self):
        settings = self.toml_config('[volcano]\ncheck_interval_hours = 0\n'
                                    '[quake]\ncheck_interval_minutes = 0\n')
        first = self.run_with(settings, ScriptedTransport(cap_response(CAP)))
        self.assertEqual(first.outcome, "changed")
        marker = self.fs.read(settings.volcano.marker)
        state = self.read_state(settings)
        # A historic saved publication is not a live configuration choice.
        state["products"]["volcano"].update(
            provider="weekly_html", source_key="0" * 64, etag='"old-html"')
        self.fs.write(settings.state, json_bytes(state))
        q = ScriptedTransport(quake_response(feed(feature())))
        quake = run_quake(self.fs, settings, fetcher=Fetcher(q), now=NOW + 1)
        self.assertEqual(quake.outcome, "changed")
        self.assertEqual(self.read_state(settings)["products"]["volcano"]["provider"],
                         "weekly_html")
        good = ScriptedTransport(cap_response(CAP, etag='"new-cap"'))
        result = self.run_with(settings, good, NOW + 2)
        self.assertEqual((result.outcome, result.provider), ("unchanged", "cap"))
        self.assertEqual(self.fs.read(settings.volcano.marker), marker)
        self.assertEqual([url for url, _ in good.calls], [CAP_URL])
        self.assertNotIn("If-None-Match", good.calls[0][1])
        self.assertEqual(self.read_state(settings)["products"]["volcano"]["provider"], "cap")
        next_quake = ScriptedTransport(quake_response(
            feed(feature("us2", mag=6.5), generated=(NOW + 2) * 1000)))
        quake = run_quake(self.fs, settings, fetcher=Fetcher(next_quake), now=NOW + 3)
        self.assertEqual(quake.outcome, "changed")

    def test_removed_provider_setting_refused_and_custom_cap_url_supported(self):
        for provider in ("auto", "cap", "weekly_html"):
            with self.subTest(provider=provider), self.assertRaisesRegex(
                    ConfigError, "volcano.provider.*remove this key"):
                self.toml_config(f'[volcano]\nprovider = "{provider}"\n')
        settings = self.toml_config('[volcano]\nenabled = false\n')
        transport = ScriptedTransport()
        self.assertEqual(self.run_with(settings, transport).outcome, "disabled")
        self.assertEqual(transport.calls, [])
        self.assertEqual(source_urls(settings.volcano), [])
        explicit = self.toml_config('[volcano]\nurl = "https://custom.test/report"\n')
        self.assertEqual(source_urls(explicit.volcano), ["https://custom.test/report"])
