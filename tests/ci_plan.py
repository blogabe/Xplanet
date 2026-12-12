"""Classify the checked-out PR merge and verify the final job results."""

import argparse
import os
import re
import subprocess
import sys


DOC_PATH = re.compile(rb"docs/(?:[a-z0-9][a-z0-9.-]*/)*(?:README|[a-z0-9][a-z0-9.-]*)\.md")
CHANGE = re.compile(rb":(?:000000 100644 [0-9a-f]+ [0-9a-f]+ A|100644 100644 [0-9a-f]+ [0-9a-f]+ M)")
SHA = re.compile(r"[0-9a-f]{40}")
RELEASE_RECORD = b"docs/release-verification.md"
FULL_JOBS = ("macos", "plasma_wallpaper", "configurator_ui", "configurator_style", "renderer_integration")


def docs_only(diff):
    """Allow only added/edited regular Markdown in the checked docs surface."""
    changes = diff.split(b"\0")
    if not changes or changes[-1] != b"":
        return False
    changes.pop()
    if not changes or len(changes) % 2:
        return False
    return all(
        CHANGE.fullmatch(entry)
        and path != RELEASE_RECORD
        and (path == b"README.md" or DOC_PATH.fullmatch(path))
        for entry, path in zip(changes[::2], changes[1::2])
    )


def classify(base, head, revision, *, cwd=None):
    """Default to full unless the tested merge is exactly the expected PR pair."""
    if not all(SHA.fullmatch(value) for value in (base, head, revision)):
        return "full"
    try:
        checked_out = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=cwd
        ).decode("ascii").strip()
        if checked_out != revision:
            return "full"
        parents = subprocess.check_output(
            ["git", "show", "-s", "--format=%P", revision, "--"], cwd=cwd
        ).decode("ascii").split()
        if parents != [base, head]:
            return "full"
        diff = subprocess.check_output(
            ["git", "diff", "--raw", "--no-renames", "--no-ext-diff", "--no-textconv",
             "-z", base, revision, "--"], cwd=cwd
        )
    except (OSError, subprocess.CalledProcessError, UnicodeError):
        return "full"
    return "docs" if docs_only(diff) else "full"


def gate_errors(plan, results):
    """Only a successful classifier can authorize skipping full jobs."""
    if plan not in {"docs", "full"}:
        return ["No verified CI plan"]
    expected = {"classify": "success", "docs": "success", "configurator": "success"}
    expected.update(dict.fromkeys(FULL_JOBS, "skipped" if plan == "docs" else "success"))
    return [
        f"{job}: expected {wanted}, got {results.get(job) or 'no result'}"
        for job, wanted in expected.items()
        if results.get(job) != wanted
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("classify", "gate"))
    args = parser.parse_args()
    if args.mode == "classify":
        plan = classify(os.environ["BASE_SHA"], os.environ["HEAD_SHA"], os.environ["TEST_SHA"])
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            print(f"plan={plan}", file=output)
        print(f"Launcher PR test plan: {plan}")
        return 0
    errors = gate_errors(os.environ.get("CI_PLAN"), {
        key: os.environ.get(f"RESULT_{key.upper()}")
        for key in ("classify", "docs", "configurator", *FULL_JOBS)
    })
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("Launcher PR gate passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
