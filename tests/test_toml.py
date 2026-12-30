import contextlib
import io
import json
import re
import tomllib
from unittest.mock import patch

from totalmarker.cli import main
from totalmarker.config import AuthSpec, REMOVED_KEYS, REMOVED_NAMES, TOML_DURATION_SCALES, TOML_KEYS, load
from totalmarker.errors import ConfigError, DownloadError
from totalmarker.http import HTTPTransport
from .support import PROJECT, Sandbox


class TomlConfigurationTests(Sandbox):
    def toml(self, text, name="config.toml"):
        (self.root / name).write_text(text)
        return load(self.fs, name)

    def test_range_and_provider_diagnostics_name_supplied_toml_keys(self):
        for body, key, legacy in (
            ('[volcano]\nprovider="unknown"', 'volcano.provider', 'VolcanoProvider'),
            ('[cloud]\ncheck_interval_minutes=-1', 'cloud.check_interval_minutes', 'CloudCheckIntervalSeconds'),
            ('[labels]\nwarning_quake_seconds=-1', 'labels.warning_quake_seconds', 'LabelWarningQuake'),
            ('[quake]\nimage_transparent="bad"', 'quake.image_transparent', 'QuakeImageTransparent'),
        ):
            with self.subTest(key=key), self.assertRaises(ConfigError) as error:
                self.toml(body)
            self.assertIn(key, str(error.exception))
            self.assertNotIn(legacy, str(error.exception))

    def test_blank_xeric_credentials_validate_but_cannot_fetch(self):
        settings = self.toml("""
[cloud]
provider = "xeric"
resolution = 2048
[cloud.xeric]
username = ""
password = ""
""")
        self.assertEqual(settings.provider, "xeric")
        self.assertEqual(settings.resolution, 2048)
        with self.assertRaisesRegex(DownloadError, "authentication is missing"):
            settings.auth.resolve({})

    def test_custom_never_uses_xeric_credentials(self):
        settings = self.toml("""
[cloud]
provider = "custom"
custom.url_template = "https://cloud.example.invalid/map.jpg"
[cloud.xeric]
username = "DUMMY_XERIC_USER"
password = "DUMMY_XERIC_PASSWORD"
""")
        self.assertEqual(settings.auth.mode, "none")
        self.assertIsNone(settings.auth.resolve({}))

    def test_optional_environment_references(self):
        settings = self.toml("""
[cloud]
provider = "custom"
[cloud.custom]
url_template = "https://cloud.example.invalid/map.jpg"
username_env = "DUMMY_USER_ENV"
password_env = "DUMMY_PASS_ENV"
""")
        self.assertEqual(settings.auth.resolve({"DUMMY_USER_ENV": "DUMMY_USER",
                                                "DUMMY_PASS_ENV": "DUMMY_PASSWORD"}),
                         ("DUMMY_USER", "DUMMY_PASSWORD"))

    def test_old_ini_file_is_refused_instead_of_using_defaults(self):
        for name in ("totalmarker.ini", "totalmarker"):
            with self.subTest(name=name), self.assertRaisesRegex(ConfigError, "INI settings"):
                self.toml("[totalmarker]\nQuakeCheckIntervalSeconds = 1200\n", name=name)

    def test_removed_toml_name_is_refused_with_its_replacement(self):
        with self.assertRaisesRegex(
                ConfigError, r"labels\.warning_storm_seconds.*labels\.warning_storm_hours, in hours"):
            self.toml("[labels]\nwarning_storm_seconds = 7200\n")
        with self.assertRaisesRegex(ConfigError, "LabelWarningStorm.*warning_storm_hours"):
            self.toml('[storm]\nLabelWarningStorm = "7200"\n')
        with self.assertRaisesRegex(ConfigError, "CloudPassword") as error:
            self.toml('[legacy]\nCloudPassword = "DUMMY_PASSWORD"\n')
        self.assertNotIn("DUMMY", str(error.exception))

    def test_every_removed_name_is_refused_and_no_current_name_is(self):
        self.assertFalse(REMOVED_KEYS.keys() & TOML_KEYS.keys())
        self.assertFalse(REMOVED_NAMES.keys() & {part for key in TOML_KEYS for part in key.split(".")})
        for dotted in REMOVED_KEYS:
            section, _, key = dotted.rpartition(".")
            with self.subTest(name=dotted), self.assertRaisesRegex(ConfigError, "no longer supported"):
                self.toml(f"[{section}]\n{key} = 1\n")
            with self.subTest(quoted=dotted), self.assertRaisesRegex(ConfigError, "no longer supported"):
                self.toml(f'"{dotted}" = 1\n')
        for name, _ in REMOVED_NAMES.values():
            for table in ("", "[legacy]\n"):
                with self.subTest(name=name, table=table), self.assertRaisesRegex(
                        ConfigError, "no longer supported"):
                    self.toml(f"{table}{name} = 1\n")

    def test_old_names_stay_deferred_where_older_versions_never_read_them(self):
        for table, key in (("future", "CloudPassword"),
                           ("totalmarker", "QuakeCheckIntervalSeconds"), ("cloud", "check_interval_days"),
                           ("cloud", "CloudURL"), ("storm", "labelwarningstorm"),
                           ("storm", "StormOutput"), ("santa", "future_setting")):
            with self.subTest(table=table, key=key):
                settings = self.toml(f"[{table}]\n{key} = 1\n")
                self.assertEqual(settings.deferred_settings, {f"{table}.{key}": 1})

    def test_old_santa_feed_table_is_refused(self):
        for text, name in (("[santa]\nenabled = true\nfreshness_seconds = 3600\n", "freshness_seconds"),
                           ("[santa]\nenabled = true\nfuture_setting = 1\n", "future_setting"),
                           ('"santa.enabled" = true\n', "santa.enabled")):
            with self.subTest(name=name), self.assertRaisesRegex(ConfigError, name):
                self.toml(text)

    def test_deferred_future_structures_are_retained_without_rewrite(self):
        raw = b"""
[cloud]
provider = "custom"
custom.url_template = "https://cloud.example.invalid/map.jpg"
[storms]
providers = ["future-a", "future-b"]
enabled = true
[storms.forecast]
hours = 72
"""
        (self.root / "config.toml").write_bytes(raw)
        settings = load(self.fs, "config.toml")
        self.assertEqual(settings.deferred_settings, {
            "storms.providers": ["future-a", "future-b"],
            "storms.enabled": True, "storms.forecast.hours": 72})
        self.assertEqual((self.root / "config.toml").read_bytes(), raw)

    def test_invalid_healthy_label_color_is_rejected(self):
        for value in ('"#E6EEF5"', '"0xE6EEF"', '"0xE6EEFG"', '"Green image=none"', '42'):
            with self.subTest(value=value), self.assertRaisesRegex(ConfigError, "label"):
                self.toml(f"[labels.colors]\nok = {value}\n")

    def test_invalid_toml_and_wrong_types_are_sanitized(self):
        for raw in [b'[cloud]\npassword = "DUMMY_UNTERMINATED',
                    b'\xffDUMMY_INVALID_UTF8', b'[cloud]\nresolution = [2048, 4096]',
                    b'[cloud]\nresolution = 2020-06-23',
                    b'[cloud]\nprovider = ["DUMMY_BAD_TYPE"]']:
            with self.subTest(raw=raw):
                (self.root / "config.toml").write_bytes(raw)
                with self.assertRaises(ConfigError) as error:
                    load(self.fs, "config.toml")
                self.assertNotIn("DUMMY", str(error.exception))

    def test_canonical_cloud_variants_load_without_rewrite(self):
        from .support import cloud_template
        for provider in ("custom", "xeric"):
            with self.subTest(provider=provider):
                raw = cloud_template(provider).encode()
                (self.root / "example.toml").write_bytes(raw)
                settings = load(self.fs, "example.toml")
                self.assertEqual(settings.provider, provider)
                self.assertEqual((self.root / "example.toml").read_bytes(), raw)
                if settings.provider == "custom":
                    self.assertTrue(settings.url.startswith("https://cloud.example.invalid/"))
                    self.assertIsNone(settings.auth.resolve({}))
                else:
                    with self.assertRaises(DownloadError):
                        settings.auth.resolve({})

    def test_example_hides_internal_paths_without_changing_defaults_or_overrides(self):
        path = self.root / "example.toml"
        path.write_bytes((PROJECT / "config/totalmarker.example.toml").read_bytes())
        document = tomllib.loads(path.read_text())
        for section in ("paths", "quake", "volcano", "storm", "norad", "eclipse"):
            self.assertNotIn("journal", document[section])
        self.assertNotIn("state", document["paths"])
        self.assertNotIn("lock", document["paths"])
        settings = load(self.fs, "example.toml")
        self.assertEqual(settings.state, ".state/totalmarker/state.json")
        self.assertEqual(settings.lock, ".state/totalmarker/job.lock")
        self.assertEqual(settings.journal, ".state/totalmarker/pending.json")
        for section in ("quake", "volcano", "storm", "norad", "eclipse"):
            self.assertEqual(getattr(settings, section).journal,
                             f".state/totalmarker/{section}-pending.json")
        path.write_text('[paths]\njournal=".state/totalmarker/custom.json"\nstate=".state/totalmarker/custom-state.json"\nlock=".state/totalmarker/custom.lock"\n'
                        '[storm]\njournal=".state/totalmarker/other-storm.json"\n')
        override = load(self.fs, "example.toml")
        self.assertEqual(override.state, ".state/totalmarker/custom-state.json")
        self.assertEqual(override.lock, ".state/totalmarker/custom.lock")
        self.assertEqual(override.journal, ".state/totalmarker/custom.json")
        self.assertEqual(override.storm.journal, ".state/totalmarker/other-storm.json")

    def test_durations_are_read_in_the_unit_their_name_ends_with(self):
        self.assertEqual(len(TOML_DURATION_SCALES), 12)
        self.assertLessEqual(set(TOML_DURATION_SCALES), set(TOML_KEYS))
        for dotted in TOML_DURATION_SCALES:
            section, _, key = dotted.partition(".")
            for invalid in ("true", "1.5", '"60"', "-1"):
                with self.subTest(key=dotted, invalid=invalid), self.assertRaises(ConfigError):
                    self.toml(f"[{section}]\n{key}={invalid}\n")
        settings = self.toml("[cloud]\ncheck_interval_minutes=30\ntimeout_seconds=7\n"
                             "[volcano]\ncheck_interval_hours=23\n[norad]\nmax_age_days=3\n"
                             "[labels]\nwarning_quake_hours=3\nwarning_norad_days=2\n")
        self.assertEqual((settings.interval, settings.timeout, settings.volcano.interval,
                          settings.norad.max_age, settings.quake.warning, settings.norad.warning),
                         (1800, 7, 82800, 259200, 10800, 172800))

    def test_omitted_quake_interval_matches_the_shipped_template(self):
        omitted = self.toml("")
        example = self.toml((PROJECT / "config/totalmarker.example.toml").read_text())
        self.assertEqual(omitted.quake.interval, 1080)
        self.assertEqual(omitted.quake.interval, example.quake.interval)

    def test_omitted_download_limits_keep_defaults_and_accept_overrides(self):
        settings = self.toml((PROJECT / "config/totalmarker.example.toml").read_text())
        self.assertEqual((settings.max_bytes, settings.quake.max_bytes,
                          settings.storm.max_bytes, settings.volcano.max_bytes),
                         (32 << 20, 32 << 20, 16 << 20, 8 << 20))
        self.assertEqual((settings.norad.max_bytes, settings.norad.group_max_bytes,
                          settings.eclipse.max_bytes), (64 << 10, 1 << 20, 2 << 20))
        override = self.toml("[cloud]\nmax_bytes=67108864\n[norad]\ngroup_max_bytes=2048\n")
        self.assertEqual((override.max_bytes, override.norad.group_max_bytes), (64 << 20, 2048))

    def test_segmented_project_example_applies_quake_volcano_and_storm(self):
        raw = (PROJECT / "config/totalmarker.example.toml").read_bytes()
        document = tomllib.loads(raw.decode("utf-8"))
        self.assertEqual(document["volcano"]["url"], "")
        self.assertEqual(list(document), ["paths", "labels", "cloud", "aurora", "quake",
                                          "storm", "volcano", "eclipse", "norad", "meteor_showers"])
        self.assertEqual([k for k in document["labels"] if k.startswith("warning_")],
                         ["warning_cloud_hours", "warning_quake_hours",
                          "warning_storm_hours", "warning_volcano_days", "warning_norad_days"])
        self.assertIn("track_real_color", document["storm"])
        self.assertFalse(document["norad"]["enabled"])
        self.assertFalse(document["eclipse"]["enabled"])
        self.assertEqual(document["eclipse"]["check_interval_hours"], 24)
        self.assertTrue(document["aurora"]["enabled"])
        self.assertNotIn("santa", document)
        (self.root / "example.toml").write_bytes(raw)
        settings = load(self.fs, "example.toml")
        self.assertEqual(settings.quake.minimum, 6)
        self.assertEqual((settings.quake.pixel_min, settings.quake.pixel_max),
                         (None, None))
        self.assertEqual(settings.volcano.provider, "auto")
        self.assertTrue(settings.volcano.enabled)
        self.assertEqual(settings.volcano.circle_sizes, (4, 8, 12))
        self.assertEqual(settings.quake.warning, 10800)
        self.assertEqual(settings.volcano.warning, 259200)
        self.assertEqual(settings.storm.track_real_color, "Blue")
        self.assertEqual(settings.storm.warning, 10800)
        self.assertEqual(settings.deferred_settings, {})
        self.assertEqual((self.root / "example.toml").read_bytes(), raw)

    def test_project_example_documents_first_class_toml_settings(self):
        text = (PROJECT / "config/totalmarker.example.toml").read_text()
        section, documented = "", set()
        for raw in text.splitlines():
            line = raw.strip()
            if line.startswith("#"):
                line = line[1:].strip()
            if line.startswith("[") and line.endswith("]"):
                section = line.strip("[]")
            elif match := re.match(r"([a-z][a-z0-9_]*)\s*=", line):
                documented.add(f"{section}.{match[1]}")
        runtime_only = {key for key in TOML_KEYS if key.endswith(
            (".journal", ".max_bytes", ".group_max_bytes")
        )} | {"paths.state", "paths.lock"}
        self.assertFalse(runtime_only & documented)
        self.assertFalse(set(TOML_KEYS) - runtime_only - documented)

        def active_keys(table, prefix=""):
            keys = set()
            for name, value in table.items():
                dotted = prefix + name
                keys |= active_keys(value, dotted + ".") if isinstance(value, dict) else {dotted}
            return keys

        active = active_keys(tomllib.loads(text))
        self.assertFalse(active - (set(TOML_KEYS) | {"norad.groups", "norad.profiles"}))

    def test_norad_collections_and_eclipse_notice_are_typed(self):
        common = ('[cloud]\nprovider = "custom"\n'
                  'custom.url_template = "https://cloud.example.invalid/map.jpg"\n'
                  '[norad]\nenabled = false\ncatalog_ids = "25544"\n'
                  'group_max_bytes = 131072\n')
        settings = self.toml(common + '''
[[norad.groups]]
source = "stations"
name_contains = "SOYUZ"
enabled = false
color = "Blue"
[[norad.profiles]]
catalog_id = 25544
enabled = true
caption = "Station"
icon = "iss.png"
trail = [-10, 0, 5]
transparent = [0, 0, 0]
altcirc = 0
align = "Above"
[eclipse]
notice_enabled = false
''')
        self.assertFalse(settings.eclipse.notice_enabled)
        self.assertEqual(settings.norad.group_max_bytes, 131072)
        self.assertEqual(settings.norad.groups[0].name_contains, "SOYUZ")
        self.assertFalse(settings.norad.groups[0].enabled)
        self.assertEqual(settings.norad.profiles[0].style.trail, (-10, 0, 5))
        self.assertEqual(settings.deferred_settings, {})
        for bad in ('icon = "../unsafe.png"', 'caption = "bad\\\" injection"',
                    'trail = [-10, 0, 0]', 'transparent = [0, 0, 256]',
                    'color = "Blue newline"', 'altcirc = 91',
                    'altcirc = -1', 'unknown = true'):
            with self.subTest(bad=bad), self.assertRaises(ConfigError):
                self.toml(common + '[[norad.profiles]]\ncatalog_id = 25544\n' + bad)

    def test_native_quake_blank_pixel_bounds_accept_only_blanks_or_numbers(self):
        settings = self.toml('[cloud]\nprovider = "custom"\n'
                             'custom.url_template = "https://cloud.example.invalid/map.jpg"\n'
                             '[quake]\npixel_min = ""\npixel_max = 20\n')
        self.assertEqual((settings.quake.pixel_min, settings.quake.pixel_max),
                         (None, 20))
        with self.assertRaises(ConfigError):
            self.toml('[cloud]\nprovider = "custom"\n'
                      'custom.url_template = "https://cloud.example.invalid/map.jpg"\n'
                      '[quake]\npixel_min = "unspecified"\n')

    def test_cli_labels_reports_deferred_settings_and_remains_offline(self):
        self.toml("""
[cloud]
provider = "xeric"
[cloud.xeric]
username = ""
password = ""
[storms]
providers = ["future"]
""")
        raw = (self.root / "config.toml").read_bytes()
        stream = io.StringIO()
        with (patch.object(HTTPTransport, "request", side_effect=AssertionError("Network")),
              patch.object(AuthSpec, "resolve", side_effect=AssertionError("Auth")),
              contextlib.redirect_stdout(stream)):
            status = main(["--root", str(self.root), "--config", "config.toml", "labels"])
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(stream.getvalue())["deferred_settings_count"], 1)
        self.assertEqual((self.root / "config.toml").read_bytes(), raw)

    def test_outputs_cannot_overwrite_loaded_config_or_its_symlink_target(self):
        raw = b'[paths]\nimage = "config.toml"\n'
        (self.root / "config.toml").write_bytes(raw)
        with self.assertRaisesRegex(ConfigError, "configuration file"):
            load(self.fs, "config.toml")
        self.assertEqual((self.root / "config.toml").read_bytes(), raw)
        (self.root / "config.toml").write_text('[paths]\nimage = "alias.toml"\n')
        (self.root / "alias.toml").symlink_to("config.toml")
        with self.assertRaisesRegex(ConfigError, "configuration file"):
            load(self.fs, "config.toml")
