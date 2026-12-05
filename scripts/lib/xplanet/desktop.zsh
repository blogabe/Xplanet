#!/bin/zsh
emulate -R zsh
# Private foreground entrypoint owned by launchd; never call public start here.
set -u
project_root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd -P) || exit 2
script_dir="$project_root/scripts"
fail() { print -u2 -- "xplanet desktop: $1"; exit 2; }
source "$script_dir/lib/xplanet/display.zsh" || exit 2
local -a desktop_args
desktop_command
require_desktop_layer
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
local warm_transport=''
case "$XPLANET_DESKTOP_TRANSPORT" in
    warm-png) warm_transport=1 ;;
    warm-rgbx) warm_transport=raw ;;
esac
local refresh_watch="${V2_WATCH:-$XPLANET_DESKTOP_REFRESH_WATCH}" capabilities=''
unset XPLANET_DESKTOP_TRANSPORT XPLANET_DESKTOP_REFRESH_WATCH
if [[ -n "$warm_transport" || -n "$refresh_watch" ]]; then
    capabilities=$(desktop_helper_capabilities "$XPLANET_DESKTOP_HELPER") || capabilities=''
fi
if [[ -n "$warm_transport" ]]; then
    if desktop_helper_supports "$capabilities" "Warm frame transport: 1"; then
        export XPLANET_V2_WARM="$warm_transport"
    else
        print -u2 -- "xplanet desktop: the packaged helper does not advertise warm transport; using one-shot PNG"
    fi
fi
if [[ -n "$refresh_watch" ]]; then
    if desktop_helper_supports "$capabilities" "Asset refresh watch: 1"; then
        export XPLANET_V2_REFRESH_WATCH="$refresh_watch"
    else
        print -u2 -- "xplanet desktop: the packaged helper does not advertise asset watching; using the fixed refresh interval"
    fi
fi
renderer_numeric_locale
# The helper owns pacing, per-frame rendering and the pipe protocol.
exec "$XPLANET_DESKTOP_HELPER" "$XPLANET_BIN" "${XPLANET_SCENE_DIRECTORY:-$project_root}" \
    300 120 0 -- "${desktop_args[@]}"
