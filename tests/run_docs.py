"""Required offline README, navigation, runtime guide, and release-content tests."""

import unittest

from .run_core import run


def suite():
    return unittest.defaultTestLoader.loadTestsFromNames((
        "tests.test_bootstrap",
        "tests.test_docs_navigation",
        "tests.test_release_content",
        "tests.configurator.test_configurator_help",
        "tests.configurator.test_configurator.LauncherTests"
        ".test_help_and_noninteractive_config_need_no_dependencies_or_setup",
        "tests.test_ci_plan",
    ))


if __name__ == "__main__":
    raise SystemExit(not run(suite))
