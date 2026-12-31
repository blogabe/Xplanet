"""Explicit stdlib test containers; never import optional UI or local scratch."""
from pathlib import Path
from contextlib import contextmanager
import os,shutil,tempfile,unittest
import sys

TEST_ROOT=Path(__file__).resolve().parent

def module_names():
    names=[]
    for directory in (TEST_ROOT,TEST_ROOT/'configurator'):
        if not directory.is_dir():
            raise RuntimeError('Missing core test container: '+str(directory))
        for path in sorted(directory.glob('test_*.py')):
            names.append('tests.'+'.'.join(path.relative_to(TEST_ROOT).with_suffix('').parts))
    return names

def suite(*,exclude=()):
    names=module_names()
    excluded=set(exclude)
    if excluded-set(names):
        raise ValueError('Unknown test exclusions: '+', '.join(sorted(excluded-set(names))))
    return unittest.TestLoader().loadTestsFromNames([name for name in names if name not in excluded])

@contextmanager
def isolated_environment():
    """Keep identity-sensitive fixtures outside synchronized source checkouts."""
    previous={name:os.environ.get(name) for name in ('TMPDIR','XDG_CACHE_HOME')}
    previous_temp=tempfile.tempdir
    with tempfile.TemporaryDirectory(prefix='xplanet-tests-',dir='/tmp') as directory:
        root=Path(directory).resolve()
        cache=root/'cache'
        cache.mkdir()
        try:
            os.environ['TMPDIR']=str(root)
            os.environ['XDG_CACHE_HOME']=str(cache)
            tempfile.tempdir=str(root)
            yield root
        finally:
            tempfile.tempdir=previous_temp
            for name,value in previous.items():
                if value is None:
                    os.environ.pop(name,None)
                else:
                    os.environ[name]=value

ZSH_BOUNDARY_SKIPS = {
    'tests.test_launcher_wiring.LauncherWiringTests.test_products_delegate_json_and_errors_without_scheduled_banners': 'absolute',
    'tests.test_launcher_wiring.LauncherWiringTests.test_interactive_product_has_banner_and_preserves_json': 'absolute',
    'tests.test_launcher_wiring.LauncherWiringTests.test_setup_forwards_arguments_and_exit_status': 'absolute',
    'tests.test_launcher_wiring.LauncherWiringTests.test_log_trim_forwards_options_and_status_without_loading_mac_helpers': 'absolute',
    'tests.test_launcher_wiring.LauncherWiringTests.test_log_view_forwards_options_without_loading_mac_helpers': 'absolute',
    'tests.test_launcher_wiring.LauncherWiringTests.test_health_options_and_internal_menu_dashboard_keep_their_contract': 'absolute',
    'tests.test_launcher_wiring.LauncherWiringTests.test_other_commands_still_reject_extra_arguments': 'absolute',
    'tests.test_launcher_wiring.LauncherWiringTests.test_invalid_options_refuse_before_workflow_side_effects': 'absolute',
    'tests.test_launcher_wiring.LauncherWiringTests.test_regression_suite_delegates_to_totalmarker_launcher': 'absolute',
    'tests.test_launcher_wiring.LauncherWiringTests.test_santa_delegates_only_to_the_offline_replay': 'absolute',
    'tests.test_launcher_wiring.LauncherWiringTests.test_configurator_options_route_to_existing_modules_without_install_or_apply': 'absolute',
    'tests.test_launcher_wiring.LauncherWiringTests.test_diagnostics_and_wallpaper_reports_route_to_existing_helpers': 'absolute',
    'tests.test_launcher_wiring.LauncherWiringTests.test_archive_install_and_update_refuse_without_homebrew_or_git': 'absolute',
    'tests.test_launcher_wiring.LauncherWiringTests.test_wayland_and_mac_desktop_boundaries_are_platform_specific': 'absolute',
    'tests.test_launcher_wiring.LauncherWiringTests.test_help_names_install_setup_and_lifecycle_commands': 'absolute',
    'tests.configurator.test_configurator.LauncherTests.test_help_and_noninteractive_config_need_no_dependencies_or_setup': 'absolute',
    'tests.configurator.test_configurator.LauncherTests.test_configurator_helper_propagates_result_without_parsing_output': 'absolute',
    'tests.configurator.test_binary_diagnostics.BinaryDiagnosticTests.test_shell_explicit_renderer_and_missing_configuration_are_isolated': 'path',
    'tests.configurator.test_binary_diagnostics.BinaryDiagnosticTests.test_selected_resolution_is_authoritative_and_invalid_selector_has_no_path_fallback': 'path',
    'tests.configurator.test_binary_diagnostics.BinaryDiagnosticTests.test_shell_help_needs_no_interpreter_config_or_evidence': 'path',
    'tests.configurator.test_binary_diagnostics.BinaryDiagnosticTests.test_xp_222_selected_scene_before_first_overlay_refresh': 'path',
}

def unexpected_skips(result, *, portable=False):
    allowed=set()
    if portable:
        missing={'absolute':not Path('/bin/zsh').exists(),'path':shutil.which('zsh') is None}
        allowed.update(name for name,kind in ZSH_BOUNDARY_SKIPS.items() if missing[kind])
    return [(test.id(),reason) for test,reason in result.skipped if test.id() not in allowed]

def run(factory, *, portable=False):
    with isolated_environment():
        runner_options = {"verbosity": 2}
        if sys.version_info >= (3, 12) and os.environ.get("XPLANET_TEST_TIMINGS") == "1":
            runner_options["durations"] = 20
        result = unittest.TextTestRunner(**runner_options).run(factory())
        unexpected=unexpected_skips(result,portable=portable)
        for name,reason in unexpected:
            print('Unexpected skipped required check: '+name+' — '+reason,file=__import__('sys').stderr)
        return result.wasSuccessful() and not unexpected

if __name__=='__main__':
    raise SystemExit(not run(suite))
