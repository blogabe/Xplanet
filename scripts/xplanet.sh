#!/bin/zsh
emulate -R zsh

set -u

# A downloaded entry point has no checkout-local dependencies yet.
if [[ "${1:-}" == bootstrap ]]; then
    shift
    bootstrap_package=()
    case "${1:-}" in
        --homebrew-v2|--homebrew-v2-cspice|--legacy-1.6)
            bootstrap_package=("$1"); shift ;;
    esac
    if [[ "${1:-}" == --defaults ]]; then
        (( $# == 1 )) || { print -u2 -- 'xplanet.sh: --defaults cannot be combined with build flags'; exit 2; }
    else
        for bootstrap_option in "$@"; do
            [[ "$bootstrap_option" =~ '^--(with|without)-[A-Za-z0-9-]+$' ]] || {
                print -u2 -- 'xplanet.sh: bootstrap accepts an optional package selector, then --defaults or exact formula build flags'
                exit 2
            }
        done
    fi
    bootstrap_ref=${XPLANET_BOOTSTRAP_REF:-main}
    if [[ ! "$bootstrap_ref" =~ '^[A-Za-z0-9][A-Za-z0-9._/-]*$' ]]; then
        print -u2 -- "xplanet.sh: invalid XPLANET_BOOTSTRAP_REF"
        exit 2
    fi
    if [[ "${bootstrap_package[1]:-}" == --legacy-1.6 && "$bootstrap_ref" == main ]]; then
        print -u2 -- "xplanet.sh: main no longer contains legacy templates. Use a separate 1.6.2 checkout with its own configuration."
        exit 2
    fi
    bootstrap_git=$(command -v git) || {
        print -u2 -- "xplanet.sh: Git is required for bootstrap"
        exit 2
    }
    "$bootstrap_git" check-ref-format --branch "$bootstrap_ref" >/dev/null 2>&1 || {
        print -u2 -- "xplanet.sh: invalid repository branch or tag in XPLANET_BOOTSTRAP_REF"
        exit 2
    }
    bootstrap_tmp=$(mktemp -d "${TMPDIR:-/tmp}/xplanet-bootstrap.XXXXXXXX") || exit 1
    trap 'rm -rf -- "$bootstrap_tmp"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
        --output "$bootstrap_tmp/xp-bootstrap.sh" \
        "https://raw.githubusercontent.com/blogabe/Xplanet/$bootstrap_ref/scripts/xp-bootstrap.sh" || exit 1
    /bin/zsh "$bootstrap_tmp/xp-bootstrap.sh" "$bootstrap_ref" "${bootstrap_package[@]}" "$@"
    exit $?
fi
script_dir=$(CDPATH= cd -- "$(dirname -- "${0:A}")" && pwd -P)
project_root=$(CDPATH= cd -- "$script_dir/.." && pwd -P)

fail() {
    print -u2 -- "xplanet.sh: $1"
    exit 2
}

interactive_note() {
    if [[ -t 1 ]]; then
        print -- "$1"
    fi
}

usage() {
    cat <<'USAGE'
Usage: scripts/xplanet.sh [COMMAND [OPTIONS]]

With no command, an interactive terminal opens management.
Redirected input or output prints usage instead.

Explore and configure
  config       Edit and preview an Xplanet 2 scene
  preview      Render the active v2 scene at its authored size
               1.6.2 only: custom Earth frame at 1920x1080
               Output: output/preview/earth-manual.png
  render       Render the current scene at its configured size
               Output: output/preview/earth-render.png
               TOML only: either command accepts --at YYYY-MM-DDTHH:MM:SSZ

Install and maintain
  bootstrap    Clone into ~/.xplanet, then run install (Homebrew required)
  install      Review build choices, install Xplanet/Python, then setup
  setup        Prepare files, refresh markers and register optional automation
  update       Fetch Git and check the blogabe Xplanet tap, then fast-forward

Control the desktop
  start        Start the launchd-owned foreground display
  stop         Remove desktop job; stop normal/configured Xplanet processes
               Includes matching finite renders
  restart      Replace the desktop; a managed v2 restart waits for new frames
               --cleanup previews and confirms manual wallpaper cleanup first
  earth        Select the current month's configured Earth map link
  desktop-wayland  Probe, run, or restore a foreground Wayland wallpaper
                   See desktop-wayland --help (Linux only)

Refresh data (Python TotalMarker)
  clouds       Fetch the live cloud image
  quake        Fetch USGS earthquake GeoJSON
  storm        Fetch worldwide tropical-cyclone markers and tracks
  volcano      Refresh markers from configured CAP or GVP weekly HTML
  norad        Update optional, explicitly selected NORAD satellite files
  eclipse      Update optional NASA central eclipse markers and arcs
  aurora       Update NOAA aurora and select the night map, if configured
               --overlay-only writes a transparent PNG; --prepare is offline
  label        Refresh update labels without fetching (alias: labels)
  santa        Offline Santa replay (use santa --help)

Inspect and troubleshoot
  log-view     Read stderr; count repeat resize notices without changing logs
               --file PATH selects another text log within this checkout
  health       Read saved health; --live probes without updating outputs
               --verbose shows details; --json returns structured results
               --wallpaper reports macOS gallery and cache sizes (read-only)
               --desktop reports managed macOS frame status
  diagnostics  Check the next-start renderer and scene (read only)
               --verbose for detail; --save records it; --show reads it

Housekeeping and development
  cleanup      Manually remove old macOS wallpaper caches; --dry-run
  log-trim     Trim recognized logs older than 30 days; --dry-run, --days N
  test         Run the offline Python regression suite

Detailed help: install --help, update --help, config --help, config --guide,
               setup --help, health --help, diagnostics --help,
               log-view --help, log-trim --help, cleanup --help
Bare config offers one-time setup in an interactive terminal.
Use config --prepare to set up the isolated editor separately.
For planetary examples, see docs/configurator/stock-scenes.md.
NORAD and eclipse need opt-in and separate Earth display settings. Interactive
setup offers a first refresh when enabled and includes them in the selected
automation. See the optional overlays in
docs/management.md.

Workflow notes (macOS)
  Install may request macOS security approvals. Setup installs no packages
  or virtual environment; it delegates to xp-setup.sh and prompts before
  file preparation, live marker refresh and launchd activation.
  setup --dry-run and setup --check inspect directory preparation only.
  setup --defaults prepares files without prompts, refreshes or launchd.
  Xplanet 2 install --defaults also uses that preparation mode.
  setup --check-handoff DIR checks a scene bundle without preparing files
  or changing jobs.

  Update uses only the current branch's upstream. It refuses tracked changes
  and untracked/ignored collisions, fetches Git, checks Homebrew tap metadata,
  then fast-forwards. It
  rebuilds only when this tap's formula recipe changes. Installed build
  choices are preserved; no setup runs. A formula reinstall attempts a restart
  only if the custom desktop was running. With an applied scene, update keeps
  the old renderer and desktop; review/apply with the new renderer first.

  Without a selector, start uses custom configuration. An invalid selected
  revision fails instead of falling back. Apply never restarts; start uses
  one job from ~/Library/LaunchAgents with no automatic respawn or RunAtLoad.
  An old .state registration requires explicit restart to migrate.
  Stop removes that job and stops this user's normal Xplanet processes or
  configured renderer processes, including matching finite renders. Historical
  scene names are not signal targets.
  A managed v2 restart waits for a complete replacement frame batch before
  stopping the old display; a legacy restart stops before it starts.
USAGE
}

# The offline replay never loads desktop control or the live feed runner.
if [[ "${1:-}" == santa ]]; then
    shift
    exec "$script_dir/run-totalmarker" --santa-replay "$@"
fi

# This explicit Linux route never loads macOS lifecycle or Homebrew helpers.
if [[ "${1:-}" == desktop-wayland ]]; then
    [[ "$OSTYPE" == linux* ]] || fail "desktop-wayland requires Linux with a supported Wayland desktop"
    shift
    desktop_python=$(command -v python3) || fail "desktop-wayland requires Python 3.11 or later"
    PYTHONPATH="$script_dir" XPLANET_SANTA_ROOT="$project_root" \
        exec "$desktop_python" -B "$project_root/presenters/linux/desktop_wayland.py" "$@"
fi

if (( $# > 1 )) && [[ "$1" != setup && "$1" != health && "$1" != log-trim && "$1" != log-view && "$1" != config && "$1" != diagnostics && "$1" != install && "$1" != update && "$1" != aurora && "$1" != cleanup && "$1" != restart && "$1" != preview && "$1" != render ]]; then
    fail "expected exactly one command; use --help"
fi
if (( $# == 0 )); then
    switch=help
else
    switch=$1
fi

# Load only the macOS workflow needed by this command. Bootstrap above must
# remain standalone: its downloaded entry has no checkout-local helper files.
load_helpers() {
    local helper
    for helper in "$@"; do
        [[ -f "$script_dir/lib/xplanet/$helper.zsh" ]] ||
            fail "missing $helper helpers; restore the complete checkout"
        source "$script_dir/lib/xplanet/$helper.zsh" ||
            fail "could not load $helper helpers"
    done
}
if (( $# == 0 )) && [[ -t 0 && -t 1 ]]; then
    load_helpers management
    manage_xplanet
    exit $?
fi
case "$switch" in
    config) load_helpers configurator ;;
    diagnostics) load_helpers diagnostics ;;
    install) load_helpers install build-options v2-policy ;;
    update) load_helpers display update build-options ;;
    preview|render|start|stop|earth) load_helpers display ;;
    --v2-renderer-path|--v2-configurator-context) load_helpers v2-policy ;;
    cleanup) load_helpers display wallpaper-cleanup ;;
    health)
        case "${2:-}" in
            --desktop) load_helpers display ;;
            --wallpaper) load_helpers wallpaper-cleanup ;;
        esac
        ;;
    restart)
        if (( $# > 1 )); then
            [[ $# == 2 && "$2" == --cleanup ]] || fail "restart accepts only --cleanup"
            load_helpers display wallpaper-cleanup
            wallpaper_cleanup_require_terminal
        else
            load_helpers display
        fi
        ;;
esac

case "$switch" in
    help|-h|--help)
        usage
        ;;
    diagnostics)
        shift
        renderer_diagnostics "$@"
        ;;
    config)
        shift
        if (( $# == 0 )); then
            configure_xplanet_interactive configurator_confirm
        else
            configure_xplanet "$@"
        fi
        ;;
    install)
        shift
        local_package=v1
        local_v2_formula=xplanet2
        case "${1:-}" in
            --homebrew-v2) local_package=v2; shift ;;
            --homebrew-v2-cspice) local_package=v2; local_v2_formula=xplanet2-cspice; shift ;;
            --legacy-1.6) shift ;;
            *) if v2_fresh_checkout; then local_package=v2; fi ;;
        esac
        build_options_arguments "$@" || exit $?
        [[ "${1:-}" != --help ]] || { build_options_help; exit 0; }
        install_xplanet "$@"
        ;;
    update)
        shift
        local_package=v1
        local_v2_formula=xplanet2
        case "${1:-}" in
            --homebrew-v2) local_package=v2; shift ;;
            --homebrew-v2-cspice) local_package=v2; local_v2_formula=xplanet2-cspice; shift ;;
        esac
        build_options_arguments "$@" || exit $?
        [[ "${1:-}" != --help ]] || { build_options_help; exit 0; }
        [[ $# == 0 || ( $# == 1 && "$1" == --keep-options ) ]] || fail "update preserves installed options; use --keep-options to skip review"
        update_xplanet "$@"
        ;;
    test)
        "$script_dir/run-totalmarker" --test
        ;;
    --v2-renderer-path)
        [[ $# == 1 ]] || fail "--v2-renderer-path takes no arguments"
        v2_desktop_requested || fail "this checkout has not opted into v2 TOML scenes"
        v2_load_policy
        print -r -- "${XPLANET_BIN:A}"
        ;;
    --v2-configurator-context)
        [[ $# == 1 ]] || fail "--v2-configurator-context takes no arguments"
        v2_desktop_requested || fail "this checkout has not opted into v2 TOML scenes"
        v2_desktop_command "" configurator
        # A stock scene is in the installed keg, not an editable project file.
        if [[ "$V2_CONFIGURATOR_RECOVERY" == true ]]; then
            print -rl -- "${XPLANET_BIN:A}" recovery "$V2_SCENE"
            [[ -z "$V2_CONFIGURATOR_RECOVERY_REASON" ]] ||
                print -ru2 -- "xplanet recovery: $V2_CONFIGURATOR_RECOVERY_REASON"
        elif [[ "$V2_SCENE_ROOT" != "$project_root" ]]; then
            print -rl -- "${XPLANET_BIN:A}" stock
        elif [[ -n "$V2_REACTIVE" ]]; then
            print -rl -- "${XPLANET_BIN:A}" reactive "$V2_SCENE"
        else
            print -rl -- "${XPLANET_BIN:A}" project "$V2_SCENE"
        fi
        ;;
    preview)
        shift
        if v2_desktop_requested; then
            v2_render_preview earth-manual.png "$@"
            exit $?
        fi
        [[ ! -e "$project_root/config/desktop-v2.scene" && ! -L "$project_root/config/desktop-v2.scene" ]] ||
            fail "a TOML Configurator scene is selected; restore the v2 configuration or inspect with ./scripts/xplanet.sh config --show-toml-selection, then use config --use-custom-toml --expect-selected REVIEW_ID to clear it explicitly"
        (( $# == 0 )) || fail "legacy preview does not accept arguments"
        load_render_config
        prepare_preview_output earth-manual.png
        TMPDIR="$project_root/output/preview/tmp" \
        XDG_CACHE_HOME="$project_root/output/preview/cache" \
        render_frame 1920x1080 "$project_root/output/preview/earth-manual.png" \
            "$project_root/output/preview/tmp"
        ;;
    render)
        shift
        if v2_desktop_requested; then
            v2_render_preview earth-render.png "$@"
            exit $?
        fi
        [[ ! -e "$project_root/config/desktop-v2.scene" && ! -L "$project_root/config/desktop-v2.scene" ]] ||
            fail "a TOML Configurator scene is selected; restore the v2 configuration or inspect with ./scripts/xplanet.sh config --show-toml-selection, then use config --use-custom-toml --expect-selected REVIEW_ID to clear it explicitly"
        (( $# == 0 )) || fail "legacy render does not accept arguments"
        load_render_config
        [[ -n "$XPLANET_GEOMETRY" ]] || fail "xp.def XPLANET_GEOMETRY is required for render"
        prepare_preview_output earth-render.png
        TMPDIR="$project_root/output/preview/tmp" \
        XDG_CACHE_HOME="$project_root/output/preview/cache" \
        render_frame "$XPLANET_GEOMETRY" "$project_root/output/preview/earth-render.png" \
            "$project_root/output/preview/tmp"
        ;;
    start)
        start_xplanet
        ;;
    restart)
        if (( $# == 2 )); then
            desktop_lifecycle wallpaper_cleanup_transaction restart
        else
            restart_xplanet
        fi
        ;;
    cleanup)
        shift
        cleanup_xplanet "$@"
        ;;
    stop)
        stop_xplanet
        ;;
    earth)
        select_earth_map
        ;;
    log-view|log-trim)
        shift
        "$script_dir/run-totalmarker" "$switch" "$@"
        ;;
    health)
        shift
        if [[ "${1:-}" == --desktop ]]; then
            (( $# == 1 )) || fail "health --desktop must be used on its own"
            desktop_frame_health
        elif [[ "${1:-}" == --wallpaper ]]; then
            (( $# == 1 )) || fail "health --wallpaper must be used on its own"
            wallpaper_cleanup_python health
        elif [[ $# == 1 && ( "$1" == --help || "$1" == -h ) ]]; then
            "$script_dir/run-totalmarker" health "$@" || exit $?
            print -- 'macOS only: xplanet.sh health --desktop reports the managed desktop frame status.'
            print -- 'macOS only: xplanet.sh health --wallpaper reports gallery and cache storage.'
        else
            "$script_dir/run-totalmarker" health "$@"
        fi
        ;;
    label|labels)
        "$script_dir/run-totalmarker" labels
        ;;
    clouds)
        interactive_note "Fetching the live cloud image with Python TotalMarker."
        "$script_dir/run-totalmarker" clouds
        ;;
    quake)
        interactive_note "Fetching live USGS earthquake data with Python TotalMarker."
        "$script_dir/run-totalmarker" quake
        ;;
    storm)
        interactive_note "Fetching worldwide storm positions and tracks with Python TotalMarker."
        "$script_dir/run-totalmarker" storm
        ;;
    volcano)
        interactive_note "Refreshing volcano markers from the configured source with Python TotalMarker."
        "$script_dir/run-totalmarker" volcano
        ;;
    norad)
        "$script_dir/run-totalmarker" norad
        ;;
    eclipse)
        "$script_dir/run-totalmarker" eclipse
        ;;
    aurora)
        shift
        "$script_dir/run-totalmarker" aurora "$@"
        ;;
    setup)
        shift
        "$script_dir/xp-setup.sh" "$@"
        ;;
    *)
        usage >&2
        fail "unknown command: $switch"
        ;;
esac
