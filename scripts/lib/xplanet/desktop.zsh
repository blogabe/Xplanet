#!/bin/zsh
emulate -R zsh
# Private foreground entrypoint owned by launchd; never call public start here.
set -u
project_root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd -P) || exit 2
script_dir="$project_root/scripts"
fail() { print -u2 -- "xplanet desktop: $1"; exit 2; }
source "$script_dir/lib/xplanet/display.zsh" || exit 2
local launched_slot=local.xplanet.desktop launched_token=''
if (( $# )); then
    (( $# == 2 )) && desktop_label_valid "$1" && desktop_token_valid "$2" ||
        fail "invalid managed desktop slot and generation"
    launched_slot=$1
    launched_token=$2
fi
local -a desktop_args
desktop_command
if [[ -n "${V2_POLICY_BIN:-}" ]]; then
    # Start/replace preflight runs before launchd is touched. Do not decode
    # the maps again in this process; the first complete frame is readiness.
    desktop_bind_layer "no desktop frame was published"
else
    require_desktop_layer
fi
if [[ -n "${EARTH_MAP_PRE:-}" ]]; then
    select_earth_map || exit $?
fi
if [[ -n "${XPLANET_SCENE_DIRECTORY:-}" ]]; then
    # Current-directory lookup must resolve frozen native resources, not a
    # colliding checkout file. Writable renderer scratch stays outside revisions.
    if [[ ! -e "$XPLANET_SCENE_TMPDIR" && ! -L "$XPLANET_SCENE_TMPDIR" ]]; then
        mkdir -m 700 -- "$XPLANET_SCENE_TMPDIR" || fail "cannot create selected scene scratch directory"
    fi
    [[ -d "$XPLANET_SCENE_TMPDIR" && ! -L "$XPLANET_SCENE_TMPDIR" && "${XPLANET_SCENE_TMPDIR:A}" == "$XPLANET_SCENE_TMPDIR" ]] || fail "selected scene scratch directory must be real"
    cd -- "$XPLANET_SCENE_DIRECTORY" || fail "selected scene revision moved"
    desktop_args+=(-tmpdir "$XPLANET_SCENE_TMPDIR")
fi
desktop_configure_helper_transport
if [[ -n "${V2_POLICY_BIN:-}" ]]; then
    desktop_status_file "$launched_slot"
    export XPLANET_V2_STATUS_PATH="$REPLY"
    if [[ -n "$launched_token" ]]; then
        export XPLANET_V2_HANDOFF_TOKEN="$launched_token"
    fi
fi
renderer_numeric_locale
# This is the actual foreground session, not a start request or frame preflight.
# Reuse the successful version report from binding the packaged presenter.
if ! /bin/sh "$script_dir/lib/xplanet/session-identity.sh" \
    "$project_root" "$XPLANET_BIN" "${desktop_renderer_report:-}" 2>/dev/null; then
    print -- "Xplanet desktop session: launcher_commit=unknown renderer_version=unknown renderer_commit=unknown"
fi
# Only a plain live v2 scene can get a runtime overlay. Reviewed/fixed
# and reactive scenes retain their exact inputs. Never use the warm worker
# for changing Santa data: it deliberately freezes a scene and its overlays.
local frame_renderer="$XPLANET_BIN"
if [[ "${V2_LIVE:-}" == true && -z "${V2_REVIEW_ROOT:-}${V2_REACTIVE:-}" &&
      -z "${XPLANET_V2_WARM:-}" && -f "$project_root/config/totalmarker.toml" ]] &&
    "$script_dir/run-totalmarker" --santa-wallpaper --enabled; then
    export XPLANET_SANTA_RENDERER="$XPLANET_BIN"
    frame_renderer="$script_dir/lib/xplanet/santa-renderer"
fi
# The helper owns pacing, per-frame rendering and the pipe protocol.
exec "$XPLANET_DESKTOP_HELPER" "$frame_renderer" "${XPLANET_SCENE_DIRECTORY:-$project_root}" \
    300 120 0 -- "${desktop_args[@]}"
