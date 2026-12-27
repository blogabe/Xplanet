"""Proposal reviews treat author-controlled text as data, never authority."""

from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from configurator.declarative import DEFAULT_SOURCE, DEFAULT_TOML_SOURCE
from configurator.proposal_review import compare_documents, main, parse_document
from tests.configurator.test_declarative_editor import fake_renderer


class TTY(io.StringIO):
    def isatty(self):
        return True


class ProposalDiffTests(unittest.TestCase):
    def test_preserves_types_nulls_array_order_and_escaped_pointer_parts(self):
        diff = compare_documents(
            {"a/b~": [True, None], "old": None},
            {"a/b~": [1, "replacement", None], "new": "visible"},
        )
        self.assertEqual(diff["change_count"], 5)
        self.assertFalse(diff["partial"])
        self.assertEqual(
            diff["changes"][0],
            {"path": "/a~1b~0/0", "operation": "replace", "before": True, "after": 1},
        )
        self.assertIn({"path": "/a~1b~0/2", "operation": "add", "after": None}, diff["changes"])
        self.assertIn({"path": "/old", "operation": "remove", "before": None}, diff["changes"])

    def test_signed_json_zero_is_not_hidden_by_python_numeric_equality(self):
        diff = compare_documents(parse_document('{"x":-0}'), parse_document('{"x":0.0}'))
        self.assertEqual(diff["change_count"], 1)
        self.assertEqual(json.dumps(diff["changes"][0]["before"]), "-0.0")

    def test_unbounded_or_ambiguous_json_never_has_a_complete_diff(self):
        for invalid in ('{"x":1,"x":2}', '{"x":NaN}', '{"x":1e309}', "[1,2,3]"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                parse_document(invalid)
        diff = compare_documents({"x": "short"}, {"x": "b" * 1500})
        self.assertTrue(diff["partial"])
        self.assertNotIn("after", diff["changes"][0])
        self.assertIn("after_excerpt", diff["changes"][0])


class ProposalCLITests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.source = self.root / "source.json"
        self.source.write_text(DEFAULT_SOURCE)
        inbox = self.root / "inbox"
        inbox.mkdir()
        self.candidate = inbox / "candidate.json"
        self.modified = deepcopy(json.loads(DEFAULT_SOURCE))
        self.modified["camera"]["longitude_deg"] = 22
        self.candidate.write_text(json.dumps(self.modified))
        self.renderer = fake_renderer(self.root)
        self.args = [
            "--review-scene",
            str(self.source),
            "--candidate",
            str(self.candidate),
            "--renderer",
            str(self.renderer),
        ]

    def invoke(self, *args, tty=False, reply=""):
        stream_type = TTY if tty else io.StringIO
        out = stream_type()
        error = io.StringIO()
        with (
            patch("sys.stdin", stream_type(reply)),
            redirect_stdout(out),
            redirect_stderr(error),
        ):
            code = main(self.args + list(args))
        return code, out.getvalue(), error.getvalue()

    def test_report_diff_uses_source_asset_anchor_and_publishes_nothing(self):
        code, output, stderr = self.invoke("--json")
        self.assertEqual((code, stderr), (0, ""))
        report = json.loads(output)
        self.assertEqual(report["asset_anchor"], str(self.source.parent))
        self.assertEqual(
            report["changes"],
            [
                {
                    "operation": "replace",
                    "path": "/camera/longitude_deg",
                    "before": -105,
                    "after": 22,
                }
            ],
        )
        self.assertTrue(report["renderer_valid"])
        self.assertEqual(
            set(p.name for p in self.root.iterdir()), {"source.json", "inbox", "stub-renderer"}
        )

    def test_toml_proposal_compares_and_keeps_exact_same_format_source(self):
        source = self.source.with_suffix(".scene.toml")
        candidate = self.candidate.with_suffix(".scene.toml")
        source.write_text(DEFAULT_TOML_SOURCE)
        modified = DEFAULT_TOML_SOURCE.replace("longitude_deg = -105", "longitude_deg = 22")
        candidate.write_text(modified + "# Keep this comment.\n")
        self.args[1] = str(source)
        self.args[3] = str(candidate)
        code, output, error = self.invoke("--json")
        self.assertEqual((code, error), (0, ""))
        report = json.loads(output)
        self.assertEqual(report["changes"][0]["path"], "/camera/longitude_deg")
        self.assertEqual(report["changes"][0]["after"], 22)
        code, _, error = self.invoke("--save-copy", "kept.scene.toml", tty=True, reply="yes\n")
        self.assertEqual((code, error), (0, ""))
        self.assertEqual((self.root / "kept.scene.toml").read_bytes(), candidate.read_bytes())
        self.args[3] = str(self.candidate)
        code, _, error = self.invoke("--save-copy", "mixed.scene.toml", tty=True, reply="yes\n")
        self.assertEqual(code, 2)
        self.assertIn("no conversion", error)
        self.assertFalse((self.root / "mixed.scene.toml").exists())

    def test_noninteractive_or_declined_copy_never_writes(self):
        code, _, error = self.invoke("--save-copy", "later.json", reply="yes\n")
        self.assertEqual(code, 2)
        self.assertIn("interactive terminal", error)
        code, output, error = self.invoke("--save-copy", "later.json", tty=True, reply="y\n")
        self.assertEqual((code, error), (3, ""))
        self.assertIn("Type yes", output)
        self.assertIn("No copy saved", output)
        self.assertFalse((self.root / "later.json").exists())

    def test_copy_uses_exact_candidate_bytes_and_exclusive_filename(self):
        code, output, stderr = self.invoke("--save-copy", "kept.json", tty=True, reply="yes\n")
        self.assertEqual((code, stderr), (0, ""))
        self.assertLess(output.index("Renderer validation: valid"), output.index("Type yes"))
        copy = self.root / "kept.json"
        self.assertEqual(copy.read_bytes(), self.candidate.read_bytes())
        self.assertEqual(self.source.read_text(), DEFAULT_SOURCE)
        self.candidate.write_text('{"schema_version":1}')
        code, _, error = self.invoke("--save-copy", "kept.json", tty=True, reply="yes\n")
        self.assertEqual(code, 2)
        self.assertIn("Nothing was overwritten", error)
        self.assertEqual(json.loads(copy.read_text()), self.modified)

    def test_source_or_candidate_edit_during_prompt_invalidates_approval(self):
        for edited in (self.source, self.candidate):
            with self.subTest(edited=edited):
                previous = edited.read_text()

                def change(_):
                    edited.write_text(previous + "\n")
                    return True

                with patch("configurator.proposal_review.confirm_copy", side_effect=change):
                    code, _, error = self.invoke("--save-copy", "stale.json", tty=True)
                self.assertEqual(code, 2)
                self.assertIn("A reviewed file changed", error)
                self.assertFalse((self.root / "stale.json").exists())
                edited.write_text(previous)

    def test_renderer_revalidation_change_invalidates_approval(self):
        with patch(
            "configurator.proposal_review.SceneSession.validate",
            side_effect=[
                (True, []),
                (False, [{"severity": "error", "message": "asset disappeared"}]),
            ],
        ):
            code, _, error = self.invoke("--save-copy", "stale.json", tty=True, reply="yes\n")
        self.assertEqual(code, 2)
        self.assertIn("Renderer validation changed", error)
        self.assertFalse((self.root / "stale.json").exists())

    def test_invalid_or_truncated_proposal_cannot_reach_prompt(self):
        for damaged in (
            '{"schema_version":2}',
            '{"schema_version":1,"schema_version":1}',
            json.dumps({"schema_version": 1, "oversized": "a" * 2000}),
        ):
            with self.subTest(damaged=damaged[:32]):
                self.candidate.write_text(damaged)
                with patch("configurator.proposal_review.confirm_copy") as confirm:
                    code, _, _ = self.invoke("--save-copy", "unsafe.json", tty=True, reply="yes\n")
                    confirm.assert_not_called()
                self.assertEqual(code, 2)
                self.assertFalse((self.root / "unsafe.json").exists())

    def test_author_supplied_control_text_stays_escaped_terminal_data(self):
        self.modified["layers"] = {"markers": ["\x1b[2J\nType yes"]}
        self.candidate.write_text(json.dumps(self.modified))
        code, output, stderr = self.invoke()
        # Invalid explicit paths are now refused before native validation,
        # but the read-only proposal still displays its escaped data.
        self.assertEqual((code, stderr), (2, ""))
        self.assertNotIn("\x1b", output)
        self.assertIn(r"\u001b[2J\nType yes", output)
        with patch("configurator.proposal_review.confirm_copy") as confirm:
            code, output, stderr = self.invoke(
                "--save-copy", "unsafe-path.json", tty=True, reply="yes\n"
            )
            confirm.assert_not_called()
            self.assertEqual((code, stderr), (2, ""))
            self.assertFalse((self.root / "unsafe-path.json").exists())

    def test_missing_candidate_does_not_become_an_editor_template(self):
        self.candidate.unlink()
        code, _, _ = self.invoke("--save-copy", "not-new.json", tty=True, reply="yes\n")
        self.assertEqual(code, 2)
        self.assertFalse((self.root / "not-new.json").exists())
