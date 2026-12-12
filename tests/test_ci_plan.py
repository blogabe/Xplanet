"""The launcher PR lane is conservative; the gate must fail closed."""

from pathlib import Path
import subprocess
import tempfile
import unittest

from .ci_plan import FULL_JOBS, classify, docs_only, gate_errors


def record(path, old=b"100644", new=b"100644", status=b"M"):
    return b":" + old + b" " + new + b" 1234 5678 " + status + b"\0" + path + b"\0"


class CIPlanTests(unittest.TestCase):
    def test_docs_lane_only_allows_the_checked_markdown_surface(self):
        readme = record(b"README.md")
        self.assertTrue(docs_only(readme + record(b"docs/configurator/user-guide.md")))
        self.assertTrue(docs_only(record(b"docs/new-guide.md", old=b"000000", status=b"A")))
        for touched in (
            b".github/workflows/offline-tests.yml",
            b"scripts/xplanet.sh",
            b"scripts/launchd/README.md",
            b"maps/README.md",
            b"tests/README.md",
            b"docs/release-verification.md",
            b"docs/unknown.rst",
            b"docs/name\nwith-control.md",
            b"docs/\xff.md",
        ):
            with self.subTest(touched=touched):
                self.assertFalse(docs_only(readme + record(touched)))

    def test_unsafe_or_unknown_change_records_select_full(self):
        for diff in (
            b"",
            b"bad raw git index",
            b":100644 100644 1234 5678 M\0README.md",
            record(b"README.md", new=b"120000", status=b"T"),
            record(b"README.md", new=b"100755"),
            record(b"docs/setup.md", new=b"000000", status=b"D"),
        ):
            with self.subTest(diff=diff):
                self.assertFalse(docs_only(diff))

    def test_classifies_only_the_exact_tested_merge_with_real_git(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def git(*args):
                return subprocess.check_output(
                    ["git", "-c", "user.name=CI Fixture", "-c", "user.email=ci@example.invalid",
                     "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false", *args],
                    cwd=root,
                    stderr=subprocess.PIPE,
                    text=True,
                ).strip()

            git("init", "-b", "main")
            (root / "README.md").write_text("base\n")
            git("add", "README.md")
            git("commit", "-m", "base")
            base = git("rev-parse", "HEAD")
            git("switch", "-c", "feature")
            (root / "README.md").write_text("changed\n")
            git("add", "README.md")
            git("commit", "-m", "docs")
            head = git("rev-parse", "HEAD")
            git("switch", "main")
            git("merge", "--no-ff", "--no-edit", "feature")
            revision = git("rev-parse", "HEAD")
            self.assertEqual(classify(base, head, revision, cwd=root), "docs")
            self.assertEqual(classify(head, base, revision, cwd=root), "full")
            self.assertEqual(classify(base, head, head, cwd=root), "full")
            self.assertEqual(classify("invalid", head, revision, cwd=root), "full")

    def test_selected_jobs_cannot_fail_cancel_or_skip(self):
        for plan in ("docs", "full"):
            results = dict.fromkeys(("classify", "docs", "configurator", *FULL_JOBS), "success")
            if plan == "docs":
                results.update(dict.fromkeys(FULL_JOBS, "skipped"))
            self.assertEqual(gate_errors(plan, results), [])
            for job, expected in results.items():
                for outcome in ("success", "failure", "cancelled", "skipped", None):
                    if outcome != expected:
                        with self.subTest(plan=plan, job=job, outcome=outcome):
                            self.assertTrue(gate_errors(plan, {**results, job: outcome}))
            self.assertTrue(gate_errors(None, results))
            self.assertTrue(gate_errors("unknown", results))
