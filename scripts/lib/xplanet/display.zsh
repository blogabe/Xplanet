# Xplanet parses decimal CLI values using the process locale.
renderer_numeric_locale() {
    local inherited_all="${LC_ALL:-}" category
    if [[ -n "$inherited_all" ]]; then
        for category in LC_CTYPE LC_COLLATE LC_MESSAGES LC_MONETARY LC_TIME; do
            export "$category=$inherited_all"
        done
    fi
    unset LC_ALL
    export LC_NUMERIC=C
}

# Scene helpers contain literal data handling only; legacy mode stays the default.
source "$script_dir/lib/xplanet/scene.zsh" || return 2
source "$script_dir/lib/xplanet/lifecycle.zsh" || return 2
source "$script_dir/lib/xplanet/wallpaper-backends.zsh" || return 2
source "$script_dir/lib/xplanet/v2-policy.zsh" || return 2

select_earth_map() (
    local checking=false
    [[ "${1:-}" != --check ]] || checking=true
    if v2_desktop_requested; then
        v2_load_policy
    else
        [[ -f "$project_root/config/xp.def" && ! -L "$project_root/config/xp.def" ]] ||
            fail "missing real config/xp.def"
        XPLANET_HOME=''
        EARTH_MAP_PRE=''
        source "$project_root/config/xp.def"
        [[ "$XPLANET_HOME" == "$project_root" ]] || fail "xp.def XPLANET_HOME must match this project root"
    fi
    if [[ "$EARTH_MAP_PRE" == stock ]]; then
        print -- "Stock Xplanet maps selected; no monthly Earth link to change."
        exit 0
    fi
    local folder stem month source target previous='' lockdir temporary
    if [[ "$EARTH_MAP_PRE" =~ '^[A-Za-z0-9][A-Za-z0-9_.-]*$' ]]; then
        folder="$EARTH_MAP_PRE" stem="$EARTH_MAP_PRE"
    elif [[ "$EARTH_MAP_PRE" =~ '^([A-Za-z0-9][A-Za-z0-9_.-]*)/([A-Za-z0-9][A-Za-z0-9_.-]*)$' ]]; then
        # Preserve existing custom folder/stem pairs in legacy configurations.
        folder="$match[1]" stem="$match[2]"
    else
        fail "EARTH_MAP_PRE must be stock, a map set name, or a safe legacy folder/name"
    fi
    month=$(date +%m)
    [[ "$month" == <-> && "$month" -ge 1 && "$month" -le 12 ]] || fail "Cannot determine Earth map month"
    source="maps/$folder/$stem.2004${month}.3x5400x2700.png"
    target="../$source"
    for directory in maps "maps/$folder" images; do
        [[ -d "$project_root/$directory" && ! -L "$project_root/$directory" ]] ||
            fail "$directory must be a real directory"
    done
    [[ -f "$project_root/$source" && ! -L "$project_root/$source" ]] ||
        fail "Monthly map is absent or not a regular file: $source"
    for directory in .state .state/totalmarker; do
        if [[ ! -e "$project_root/$directory" && ! -L "$project_root/$directory" ]]; then
            if [[ "$checking" == true ]]; then continue; fi
            mkdir -- "$project_root/$directory" || fail "Cannot create $directory"
        fi
        [[ -d "$project_root/$directory" && ! -L "$project_root/$directory" ]] ||
            fail "$directory must be a real directory"
    done
    # Even an unchanged map needs the state lock during the real start. Check
    # its nearest existing parent before any unchanged-link early return.
    local state_parent="$project_root/.state/totalmarker"
    while [[ ! -d "$state_parent" ]]; do state_parent="${state_parent:h}"; done
    [[ -w "$state_parent" && -x "$state_parent" ]] ||
        fail "Earth map state directory must be writable and searchable: $state_parent"
    lockdir="$project_root/.state/totalmarker/map.lock.d"
    if [[ "$checking" == true ]]; then
        [[ ! -e "$lockdir" && ! -L "$lockdir" ]] || fail "Earth map selection is locked at $lockdir; another earth command may be running. If none is running after an interruption, remove that empty lock directory with rmdir and retry."
    else
        if ! mkdir -- "$lockdir" 2>/dev/null; then
            if [[ -e "$lockdir" || -L "$lockdir" ]]; then
                fail "Earth map selection is locked at $lockdir; another earth command may be running. If none is running after an interruption, remove that empty lock directory with rmdir and retry."
            fi
            fail "Cannot create Earth map lock at $lockdir; check state directory permissions and available storage."
        fi
        trap 'rmdir -- "$lockdir"' EXIT
        trap 'exit 130' INT
        trap 'exit 143' TERM
        trap 'exit 129' HUP
    fi
    cd "$project_root/images" || fail "Cannot enter images directory"
    if [[ -e earth.png || -L earth.png ]]; then
        [[ -L earth.png ]] || fail "images/earth.png is not a symlink; refusing to replace it"
        previous=$(readlink earth.png) || fail "Cannot read images/earth.png"
        if [[ "$previous" == ../assets/maps/* ]]; then
            local old_month managed=false
            for old_month in {01..12}; do
                [[ "$previous" == "../assets/maps/$folder/$stem.2004${old_month}.3x5400x2700.png" ]] && managed=true
            done
            [[ "$managed" == true ]] || fail "images/earth.png uses an unrecognized old map link; review it before starting"
        else
            [[ "$previous" =~ '^\.\./maps/[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*\.png$' ]] ||
                fail "images/earth.png is not an internal map link"
        fi
        if [[ "$previous" == "$target" ]]; then
            print -- "Earth map unchanged: $source"
            exit 0
        fi
    fi
    if [[ "$checking" == true ]]; then
        [[ -w "$project_root/images" ]] || fail "images must be writable for Earth map selection"
        print -- "Earth map prerequisites verified: $source"
        exit 0
    fi
    temporary=".earth-$$-$RANDOM.tmp"
    ln -s -- "$target" "$temporary" || fail "Cannot prepare Earth map link"
    trap 'rm -f -- "$temporary"; rmdir -- "$lockdir"' EXIT
    if [[ -n "$previous" ]]; then
        [[ -L earth.png && "$(readlink earth.png)" == "$previous" ]] ||
            fail "images/earth.png changed during selection"
    else
        [[ ! -e earth.png && ! -L earth.png ]] || fail "images/earth.png changed during selection"
    fi
    mv -f -- "$temporary" earth.png || fail "Contained Earth map link update failed"
    print -- "Earth map changed: $source"
)

load_render_config() {
    [[ -f "$project_root/config/xp.def" ]] || fail "missing config/xp.def"
    # Clear inherited values so xp.def must supply each render setting.
    XPLANET_BIN=''
    XPLANET_HOME=''
    XPLANET_CONFIG=''
    XPLANET_PROJECTION=''
    XPLANET_LONGITUDE=''
    XPLANET_LATITUDE=''
    XPLANET_GEOMETRY=''
    XPLANET_LABEL_COLOR=''
    EARTH_MAP_PRE=''
    source "$project_root/config/xp.def"
    [[ "$XPLANET_HOME" == "$project_root" ]] || fail "xp.def XPLANET_HOME must match this project root"
    [[ -x "$XPLANET_BIN" ]] || fail "xp.def XPLANET_BIN must be executable"
    [[ -n "$XPLANET_PROJECTION" ]] || fail "xp.def XPLANET_PROJECTION is required"
    [[ -n "$XPLANET_LONGITUDE" ]] || fail "xp.def XPLANET_LONGITUDE is required"
    [[ -f "$project_root/config/xp.conf" ]] || fail "missing config/xp.conf"
    latitude_args=()
    if [[ -n "$XPLANET_LATITUDE" ]]; then
        latitude_args=(-latitude "$XPLANET_LATITUDE")
    fi
}

prepare_preview_output() {
    local directory output="$project_root/output/preview/$1"
    for directory in "$project_root/output" "$project_root/output/preview" \
                     "$project_root/output/preview/tmp" "$project_root/output/preview/cache"; do
        [[ ! -L "$directory" ]] || fail "preview directories must not be symlinks"
        if [[ ! -e "$directory" ]]; then
            mkdir -m 700 -- "$directory" || fail "cannot create project-local preview directories"
        fi
        [[ -d "$directory" && ! -L "$directory" ]] || fail "preview path must be a real directory"
    done
    [[ ! -L "$output" ]] || fail "preview output must not be a symlink"
    [[ ! -e "$output" || -f "$output" ]] || fail "preview output must be a regular file"
}

# File previews use the same policy resolver and canvas/clock inputs as
# wallpaper. Render to a private sibling so a failed frame leaves the last
# completed preview in place.
v2_render_preview() (
    local filename="$1" at='' temporary=''
    unset XPLANET_PREPARED_MAP_CACHE_DIR
    local -a desktop_args
    shift
    if (( $# )); then
        [[ $# == 2 && "$1" == --at && "$2" =~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$' ]] ||
            fail "expected --at YYYY-MM-DDTHH:MM:SSZ"
        at="$2"
    fi
    v2_desktop_command "$at"
    local reviewed_digest="" selector="$project_root/config/desktop-v2.scene"
    if [[ -n "${V2_REVIEW_ROOT:-}" ]]; then
        reviewed_digest=$(shasum -a 256 < "$selector") || fail "could not identify the reviewed selection"
        v2_verified_selection && [[ "$REPLY" == "$V2_SCENE" && "$(shasum -a 256 < "$selector")" == "$reviewed_digest" ]] ||
            fail "reviewed scene changed before rendering; no preview was published"
    fi
    local report
    if report=$(LC_ALL=C "$XPLANET_BIN" -version 2>/dev/null); then
        v2_check_accent_renderer_version "$report" "${XPLANET_BIN:A}"
    fi
    prepare_preview_output "$filename"
    local directory="$project_root/output/preview"
    local output="$directory/$filename"
    temporary=$(/usr/bin/mktemp "$directory/.frame.XXXXXXXX") || fail "could not prepare a private PNG"
    trap 'rm -f -- "$temporary"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    trap 'exit 129' HUP
    cd -- "$project_root" || fail "cannot enter project root for rendering"
    renderer_numeric_locale
    TMPDIR="$directory/tmp" XDG_CACHE_HOME="$directory/cache" \
        "$XPLANET_BIN" --frame-pipe scene "${desktop_args[@]}" > "$temporary" || return $?
    [[ -s "$temporary" ]] || fail "renderer returned an empty frame"
    if [[ -n "$reviewed_digest" ]]; then
        v2_verified_selection && [[ "$REPLY" == "$V2_SCENE" && "$(shasum -a 256 < "$selector")" == "$reviewed_digest" ]] ||
            fail "reviewed scene or dependencies changed during rendering; no preview was published"
    fi
    prepare_preview_output "$filename"
    /bin/mv -f -- "$temporary" "$output" || fail "could not publish the new preview"
)

render_frame() (
    local renderer="${XPLANET_BIN:a}" geometry="$1" output="$2" temporary="$3"
    # Xplanet checks cwd before -searchdir. Use the same checkout cwd as the
    # custom desktop job, regardless of where preview/render was invoked.
    cd -- "$project_root" || fail "cannot enter project root for rendering"
    renderer_numeric_locale
    "$renderer" -body earth \
        -searchdir "$project_root" \
        -config "$project_root/config/xp.conf" \
        -projection "$XPLANET_PROJECTION" \
        "${latitude_args[@]}" \
        -longitude "$XPLANET_LONGITUDE" \
        -labelpos +10-45 \
        -date_format "%D at %r" \
        -color "${XPLANET_LABEL_COLOR:-green2}" \
        -geometry "$geometry" \
        -output "$output" \
        -tmpdir "$temporary" \
        -num_times 1
)

desktop_private_definition() {
    local feature=$1 definition="$project_root/config/xp.def" mode
    [[ -f "$definition" && ! -L "$definition" && -O "$definition" &&
        "${definition:A}" == "$definition" ]] ||
        fail "$feature requires an owned local config/xp.def without symlinks"
    mode=$(/usr/bin/stat -f %Lp "$definition") ||
        fail "cannot inspect $feature config/xp.def permissions"
    [[ "$mode" == <-> && "$mode" != *[89]* ]] && (( (8#$mode & 8#22) == 0 )) ||
        fail "$feature requires config/xp.def not writable by group or other users"
}

desktop_watch_config() {
    [[ -n "$XPLANET_DESKTOP_REFRESH_WATCH" ]] || return 0
    desktop_private_definition "change-driven refresh"
    local -a entries
    local path full
    entries=("${(@f)XPLANET_DESKTOP_REFRESH_WATCH}")
    (( ${#entries} <= 64 )) || fail "watch at most 64 desktop refresh paths"
    for path in "${entries[@]}"; do
        [[ ${#path} -le 1024 && "$path" =~ '^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*$' &&
            "/$path/" != *'/../'* && "/$path/" != *'/./'* ]] ||
            fail "XPLANET_DESKTOP_REFRESH_WATCH requires project-relative paths without spaces or dot segments, one per line"
        full="$project_root/$path"
        [[ "${full:A}" == "$project_root/"* ]] ||
            fail "XPLANET_DESKTOP_REFRESH_WATCH must stay inside the project directory"
        [[ ! -e "$full" || -f "$full" ]] ||
            fail "XPLANET_DESKTOP_REFRESH_WATCH requires regular files or absent paths"
    done
}

desktop_command() {
    XPLANET_SCENE_DIRECTORY=''
    XPLANET_SCENE_TMPDIR=''
    # Never take an experimental transport mode from launchd or a caller.
    # Reviewed scene revisions do not source personal shell definitions.
    unset XPLANET_V2_WARM XPLANET_DESKTOP_TRANSPORT XPLANET_DESKTOP_REFRESH_WATCH
    unset XPLANET_V2_REFRESH_WATCH XPLANET_V2_REFRESH_MOTION XPLANET_V2_PLACEMENT
    unset XPLANET_V2_CENTER_FIT XPLANET_V2_STATUS_PATH XPLANET_V2_REVIEW_ROOT XPLANET_V2_HANDOFF_TOKEN
    unset XPLANET_PREPARED_MAP_CACHE_DIR
    V2_PLACEMENT='' V2_PLACEMENT_CANVAS=''
    V2_FIT='' V2_FIT_CANVAS=''
    XPLANET_DESKTOP_TRANSPORT=one-shot
    XPLANET_DESKTOP_REFRESH_WATCH=''
    V2_WATCH=''
    V2_REVIEW_ROOT=''
    V2_SCENE=''
    V2_REACTIVE=''
    V2_POLICY_BIN=''
    if v2_desktop_requested; then
        v2_desktop_command
        XPLANET_DESKTOP_TRANSPORT="$V2_TRANSPORT"
        return 0
    fi
    [[ ! -e "$project_root/config/desktop-v2.scene" && ! -L "$project_root/config/desktop-v2.scene" ]] ||
        fail "a TOML Configurator scene is selected; restore the v2 configuration or inspect with ./scripts/xplanet.sh config --show-toml-selection, then use config --use-custom-toml --expect-selected REVIEW_ID to clear it explicitly"
    selected_scene_command && return 0
    load_render_config
    unset XPLANET_V2_WARM XPLANET_V2_REFRESH_WATCH XPLANET_V2_REFRESH_MOTION XPLANET_V2_PLACEMENT XPLANET_V2_CENTER_FIT
    desktop_watch_config
    case "$XPLANET_DESKTOP_TRANSPORT" in
        one-shot|'') XPLANET_DESKTOP_TRANSPORT=one-shot ;;
        warm-png|warm-rgbx)
            desktop_private_definition "warm transport"
            ;;
        *) fail "xp.def XPLANET_DESKTOP_TRANSPORT must be one-shot, warm-png, or warm-rgbx" ;;
    esac
    # Resolve configured symlinks once; execute the real binary rather than
    # introducing an arbitrary alias into the OS process name.
    XPLANET_BIN=${XPLANET_BIN:A}
    [[ "$XPLANET_CONFIG" == "$project_root/config" ]] ||
        fail "xp.def XPLANET_CONFIG must match this project's config directory"
    desktop_args=("-searchdir=$XPLANET_HOME" "-config=$XPLANET_CONFIG/xp.conf"
                  "-projection=$XPLANET_PROJECTION" "${latitude_args[@]}"
                  "-longitude=$XPLANET_LONGITUDE" -labelpos=+10-45
                  '-date_format=%D at %r' "-color=${XPLANET_LABEL_COLOR:-green2}")
    if [[ -n "$XPLANET_GEOMETRY" ]]; then
        desktop_args+=("-geometry=$XPLANET_GEOMETRY")
    fi
}

desktop_bind_layer() {
    resolve_desktop_layer_helper "$XPLANET_BIN" ||
        fail "$REPLY; ${1:-the desktop job was left unchanged}"
    XPLANET_BIN=${XPLANET_BIN:A}
    XPLANET_DESKTOP_HELPER="$REPLY"
    if [[ -n "${V2_POLICY_BIN:-}" ]]; then
        v2_check_accent_renderer_version "$desktop_renderer_report" "$XPLANET_BIN"
    fi
    if [[ -n "${V2_PLACEMENT:-}" ]]; then
        local capabilities
        capabilities=$(desktop_helper_capabilities "$XPLANET_DESKTOP_HELPER") &&
            desktop_helper_supports "$capabilities" "Desktop placement: 1" ||
            fail "the packaged presenter does not support desktop placement; the desktop job was left unchanged"
        [[ -n "$V2_SCENE" && -z "$V2_REACTIVE" ]] ||
            fail "desktop placement requires an authored TOML scene"
        V2_PLACEMENT_CANVAS=$("$XPLANET_BIN" --scene-size "$V2_SCENE" --project-root "${V2_SCENE_ROOT:-$project_root}") &&
            [[ "$V2_PLACEMENT_CANVAS" == <1-32768>x<1-32768> ]] ||
            fail "could not read the authored placement dimensions; the desktop job was left unchanged"
    elif [[ -n "${V2_FIT:-}" ]]; then
        local capabilities
        capabilities=$(desktop_helper_capabilities "$XPLANET_DESKTOP_HELPER") &&
            desktop_helper_supports "$capabilities" "Desktop centered fit: 1" ||
            fail "the packaged presenter does not support centered fit; ${1:-the desktop job was left unchanged}"
        desktop_helper_supports "$desktop_renderer_report" "Display label scale: 1" ||
            fail "the renderer does not support centered-fit label scaling; ${1:-the desktop job was left unchanged}"
        [[ -n "$V2_SCENE" && -z "$V2_REACTIVE" ]] ||
            fail "desktop.fit requires an authored TOML scene"
        V2_FIT_CANVAS=$("$XPLANET_BIN" --scene-size "$V2_SCENE" --project-root "${V2_SCENE_ROOT:-$project_root}") &&
            [[ "$V2_FIT_CANVAS" == <1-32768>x<1-32768> ]] ||
            fail "could not read the authored fit dimensions; ${1:-the desktop job was left unchanged}"
    fi
}

desktop_configure_helper_transport() {
    local warm_transport=''
    case "$XPLANET_DESKTOP_TRANSPORT" in
        warm-png) warm_transport=1 ;;
        warm-rgbx) warm_transport=raw ;;
    esac
    local refresh_watch="${V2_WATCH:-$XPLANET_DESKTOP_REFRESH_WATCH}" capabilities=''
    unset XPLANET_DESKTOP_TRANSPORT XPLANET_DESKTOP_REFRESH_WATCH
    if [[ -n "${V2_FIT:-}" && -n "$warm_transport" ]]; then
        print -u2 -- "xplanet desktop: centered fit currently uses one-shot PNG"
        warm_transport=''
    fi
    if [[ -n "$warm_transport" || -n "$refresh_watch" ]]; then
        capabilities=$(desktop_helper_capabilities "$XPLANET_DESKTOP_HELPER") || capabilities=''
    fi
    if [[ -n "$warm_transport" ]]; then
        if [[ -n "${V2_REACTIVE:-}" ]]; then
            print -u2 -- "xplanet desktop: reactive scenes currently use one-shot PNG"
        elif desktop_helper_supports "$capabilities" "Warm frame transport: 1" &&
             { [[ -z "${V2_POLICY_BIN:-}" ]] ||
               desktop_helper_supports "$desktop_renderer_report" "Authored frame worker: 1"; }; then
            export XPLANET_V2_WARM="$warm_transport"
        else
            print -u2 -- "xplanet desktop: the packaged renderer or helper does not advertise the required warm transport; using one-shot PNG"
        fi
    fi
    if [[ -n "$refresh_watch" ]]; then
        if desktop_helper_supports "$capabilities" "Asset refresh watch: 1"; then
            export XPLANET_V2_REFRESH_WATCH="$refresh_watch"
        else
            print -u2 -- "xplanet desktop: the packaged helper does not advertise asset watching; using the fixed refresh interval"
        fi
    fi
    if [[ -n "${V2_REVIEW_ROOT:-}" ]]; then
        export XPLANET_V2_REVIEW_ROOT="$V2_REVIEW_ROOT"
    fi
    if [[ -n "${V2_PLACEMENT:-}" ]]; then
        export XPLANET_V2_PLACEMENT="$V2_PLACEMENT_CANVAS$V2_PLACEMENT"
    elif [[ -n "${V2_FIT:-}" ]]; then
        export XPLANET_V2_CENTER_FIT="$V2_FIT_CANVAS"
    fi
    desktop_map_cache
}

# Let ordinary one-shot TOML frames reuse exact reduced relief maps (renderer
# 2.2.5+; older renderers ignore this). The renderer verifies every entry and
# falls back to the original map, so an unusable directory only costs speed.
# A file in its place keeps the cache off, also for the launchd job.
desktop_map_cache() {
    unset XPLANET_PREPARED_MAP_CACHE_DIR
    [[ -n "${V2_POLICY_BIN:-}" && -z "${V2_REVIEW_ROOT:-}${V2_REACTIVE:-}${XPLANET_V2_WARM:-}" &&
       "${HOME:-}" == /* ]] || return 0
    local caches="${HOME:A}/Library/Caches" directory acl
    local -a trusted
    directory="$caches/xplanet/prepared-maps"
    # Refuse links: the cache must not land in synced or shared storage.
    [[ -d "$caches" && "${directory:A}" == "$directory" ]] || return 0
    [[ -e "$directory" ]] || (umask 077; mkdir -p -- "$directory") 2>/dev/null || return 0
    # Glob qualifiers: directories owned by this user. Others must not be able
    # to replace the cache (parents) or open it at all (the cache itself).
    trusted=("$caches"(N/Uf:go-w:) "${directory:h}"(N/Uf:go-w:) "$directory"(N/Uf:go-rwx:))
    (( $#trusted == 3 )) || return 0
    # Mode bits do not show macOS ACLs. Refuse any entry that allows access.
    acl=$(LC_ALL=C /bin/ls -lde -- "$caches" "${directory:h}" "$directory" 2>/dev/null) || return 0
    [[ "$acl" != *[0-9]": "*" allow "* ]] || return 0
    export XPLANET_PREPARED_MAP_CACHE_DIR="$directory"
}

# The presenter reports the executable it was handed, which may be the
# seasonal wrapper. Call after resolving the actual helper transport.
desktop_frame_renderer() {
    REPLY="$XPLANET_BIN"
    # Only a plain live v2 scene can get a runtime overlay. Reviewed/fixed,
    # reactive, and warm scenes keep their original inputs.
    if [[ "${V2_LIVE:-}" == true && -z "${V2_REVIEW_ROOT:-}${V2_REACTIVE:-}" &&
          -z "${XPLANET_V2_WARM:-}" && -f "$project_root/config/totalmarker.toml" ]] &&
        "$script_dir/run-totalmarker" --santa-wallpaper --desktop-overlay-enabled; then
        REPLY="$script_dir/lib/xplanet/santa-renderer"
    fi
}

# Run the same native display plan and transport off-screen for a restart.
# Use no small-frame fallback: it can omit marker fonts and label layout.
desktop_trial_displays() (
    local capabilities
    local consequence=$1
    capabilities=$(desktop_helper_capabilities "$XPLANET_DESKTOP_HELPER") &&
        desktop_helper_supports "$capabilities" "Desktop native preflight: 1" ||
        fail "the packaged desktop helper cannot preflight native displays; install the paired renderer package; $consequence"
    desktop_configure_helper_transport
    renderer_numeric_locale
    "$XPLANET_DESKTOP_HELPER" --check-desktop "$XPLANET_BIN" "${XPLANET_SCENE_DIRECTORY:-$project_root}" \
        300 30 1 -- "${desktop_args[@]}" ||
        fail "the scene did not render at native display sizes during preflight; $consequence"
)

# Decode the selected scene before handing off to launchd, at a small fixed
# frame size. Decoding still touches real maps; cap the time spent in this
# first-frame check, including when using an older renderer.
desktop_trial_frame() (
    unsetopt BG_NICE
    zmodload zsh/zselect && zmodload zsh/parameter ||
        fail "could not bound the desktop render preflight"
    # The caller supplies the budget, not the shell environment.
    local -F budget=$1
    shift
    local -F SECONDS=0
    local pid job=''
    trap '[[ -z "$job" ]] || kill -KILL "%$job" 2>/dev/null || true' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    trap 'exit 129' HUP
    renderer_numeric_locale
    "$XPLANET_BIN" --frame-pipe 64x64 "$@" > /dev/null &
    pid=$!
    # Address the particular shell job, not a possibly recycled PID.
    # A very fast child can already be gone from jobstates; wait still
    # collects its saved status in that case.
    job=${(k)jobstates[(r)*:${pid}=*]}
    if [[ -n "$job" ]]; then
        # Sleep durations can overrun on a busy host. Use elapsed time,
        # rather than counting polls, to enforce the preflight budget.
        while (( SECONDS < budget )) && [[ ${jobstates[$job]:-} == (running|suspended):* ]]; do
            builtin zselect -t 5 || true
        done
        if [[ ${jobstates[$job]:-} == (running|suspended):* ]]; then
            kill -KILL "%$job" 2>/dev/null || true
            wait "$pid" 2>/dev/null || true
            job=''
            return 124
        fi
    fi
    local result=0
    wait "$pid" || result=$?
    job=''
    return "$result"
)

require_desktop_layer() {
    desktop_bind_layer "$@"
    local consequence=${1:-the desktop job was left unchanged}
    if [[ -n "${V2_SCENE:-}" && -z "${V2_REACTIVE:-}" ]]; then
        local validation
        if ! validation=$("$XPLANET_BIN" --validate --scene "$V2_SCENE" --project-root "${V2_SCENE_ROOT:-$project_root}"); then
            # Native validation reports the failing field and path on stdout.
            [[ -z "$validation" ]] || print -ru2 -- "$validation"
            fail "the TOML scene did not pass validation; $consequence"
        fi
    fi
    if [[ -n "${V2_SCENE:-}${V2_REACTIVE:-}" ]]; then
        if [[ "${2:-}" == native-restart ]]; then
            desktop_trial_displays "$consequence"
            return $?
        fi
        local scene_kind='TOML' result=0
        [[ -z "${V2_REACTIVE:-}" ]] || scene_kind='reactive'
        local -a trial_args=("${desktop_args[@]}")
        if [[ -n "${V2_FIT:-}" ]]; then
            # The renderer can differ from the policy reader; exercise the
            # scaling argument before touching the running desktop.
            trial_args+=(--display-label-scale 1000)
        fi
        desktop_trial_frame 20 "${trial_args[@]}" || result=$?
        if (( result == 124 )); then
            fail "the $scene_kind scene trial render timed out after 20 seconds; $consequence"
        elif (( result != 0 )); then
            if [[ -n "${V2_FIT:-}" ]]; then
                fail "the centered-fit scene did not render during preflight; check the matching renderer and scene; $consequence"
            fi
            fail "the $scene_kind scene did not render during preflight; $consequence"
        fi
    elif desktop_needs_map_codec_check; then
        desktop_map_codec_check "$XPLANET_BIN" "${XPLANET_SCENE_DIRECTORY:-$project_root}" "${desktop_args[@]}" ||
            fail "$REPLY; $consequence"
    fi
}

# One foreground desktop service per GUI user. The existing login trigger
# remains separate; it calls public start and must never kickstart itself.
desktop_label=local.xplanet.desktop
desktop_domain="gui/$EUID"

source "$script_dir/lib/xplanet/desktop-agent.zsh" || return 2

_start_xplanet() {
    local -a desktop_args
    local map_note attempt job_info registered=false desktop_label
    desktop_command
    if [[ "${2:-}" == native-checked && -n "${V2_POLICY_BIN:-}" ]]; then
        desktop_bind_layer "the scene could not be rebound after desktop preflight"
    else
        require_desktop_layer
    fi
    command -v launchctl >/dev/null || fail "launchctl is required for the desktop"
    if ! desktop_find_loaded_slot; then
        desktop_recover_login_slots && desktop_find_loaded_slot ||
            fail "two Xplanet desktop slots are registered; use stop before starting a new display"
    fi
    desktop_label=$REPLY
    desktop_agent_preflight "${1:-}"
    if job_info=$(launchctl print "$desktop_domain/$desktop_label" 2>/dev/null); then
        if [[ ! -e "$desktop_plist" && ! -L "$desktop_plist" &&
              "$job_info" == *"path = $desktop_plist"$'\n'* ]]; then
            desktop_agent_recover_missing "$job_info" ||
                fail "desktop plist is missing and the loaded job is unverified; review it before starting"
        fi
        desktop_job_owned "$job_info" && [[ "$REPLY" == "$project_root" ]] ||
            fail "desktop job belongs to another or unverified checkout; review it before using explicit restart"
        [[ "$desktop_job_path" == "$desktop_plist" ]] ||
            fail "desktop job uses the old .state registration; use restart to migrate it safely (the current display was left running)"
        registered=true
    fi
    if [[ "$registered" == false ]]; then
        local existing
        existing=$(xplanet_pids) || fail "could not inspect Xplanet processes"
        [[ -z "$existing" ]] || fail "Xplanet is already running outside the desktop job; use restart to stop all instances and migrate"
    fi
    if [[ -n "${EARTH_MAP_PRE:-}" ]]; then
        map_note=$(select_earth_map) || return $?
    fi
    [[ -z "$map_note" ]] || interactive_note "$map_note"
    v2_save_renderer_binding || return $?
    if [[ "$registered" == false ]]; then
        desktop_agent_prepare "${1:-}" || return $?
        # A failed bootstrap can mean a concurrent registration won. Never
        # kickstart by Label alone: validate the final loaded path and identity.
        launchctl bootstrap "$desktop_domain" "$desktop_plist" || {
            launchctl print "$desktop_domain/$desktop_label" >/dev/null 2>&1 || fail "could not register desktop job"
        }
        for ((attempt = 0; attempt < 20; attempt++)); do
            job_info=$(launchctl print "$desktop_domain/$desktop_label" 2>/dev/null) && break
            sleep 0.25
        done
        [[ -n "$job_info" ]] || fail "desktop job registration is not visible in $desktop_domain; start was not requested"
    fi
    # Recheck even the already-running path; no -k, so start is idempotent.
    job_info=$(launchctl print "$desktop_domain/$desktop_label" 2>/dev/null) || fail "desktop job disappeared before start"
    desktop_job_owned "$job_info" && [[ "$REPLY" == "$project_root" && "$desktop_job_path" == "$desktop_plist" ]] ||
        fail "desktop job changed or has an unverified registration; start was not requested"
    launchctl kickstart "$desktop_domain/$desktop_label" || fail "could not start desktop job"
    interactive_note "Xplanet desktop start requested; launchd accepted the request. Rendering is asynchronous."
}

desktop_job_pid() {
    REPLY=$(/usr/bin/awk '$1 == "pid" && $2 == "=" {n++; pid=$3}
        END {if (n != 1 || pid !~ /^[1-9][0-9]*$/) exit 1; print pid}' <<< "$1")
}

# Return one private, bounded snapshot tied to an owned job's PID and generation.
# The caller must prove ownership using the loaded registration first.
desktop_frame_snapshot() {
    local file=$1 pid=$2 token=$3 snapshot
    [[ -f "$file" && ! -L "$file" && -O "$file" &&
        "$(/usr/bin/stat -f %z "$file")" == <1-65536> &&
        "$(/usr/bin/stat -f %Lp "$file")" == 600 ]] || return 1
    snapshot=$(/usr/bin/plutil -convert xml1 -o - "$file" 2>/dev/null) || return 1
    [[ "$(/usr/bin/plutil -extract schema raw -expect integer -o - - 2>/dev/null <<< "$snapshot")" == 1 &&
       "$(/usr/bin/plutil -extract pid raw -expect integer -o - - 2>/dev/null <<< "$snapshot")" == "$pid" ]] ||
        return 1
    if [[ -n "$token" ]]; then
        [[ "$(/usr/bin/plutil -extract token raw -expect string -o - - 2>/dev/null <<< "$snapshot")" == "$token" ]] ||
            return 1
    fi
    REPLY=$snapshot
}

desktop_replacement_snapshot() {
    desktop_frame_snapshot "$1" "$2" "$3" || return 1
    local snapshot=$REPLY
    [[ "$(/usr/bin/plutil -extract renderer raw -expect string -o - - 2>/dev/null <<< "$snapshot")" == "$4" &&
       "$(/usr/bin/plutil -extract scene raw -expect string -o - - 2>/dev/null <<< "$snapshot")" == "$5" ]] ||
        return 1
    REPLY=$snapshot
}

# Report only the record belonging to our presently owned launchd job.
desktop_frame_health() {
    local info pid token status_file snapshot field value desktop_label
    if ! desktop_find_loaded_slot; then
        print -u2 -- "Desktop: handoff in progress or interrupted; use stop to resolve an interrupted handoff"
        return 2
    fi
    desktop_label=$REPLY
    desktop_agent_paths read
    if ! info=$(launchctl print "$desktop_domain/$desktop_label" 2>/dev/null); then
        print -- "Desktop: not registered"
        return 0
    fi
    if ! desktop_job_owned "$info" || [[ "$REPLY" != "$project_root" ]]; then
        print -u2 -- "Desktop: a job is registered, but this checkout does not own it"
        return 2
    fi
    if ! desktop_job_reports_running "$info"; then
        print -- "Desktop: registered, not running"
        return 0
    fi
    token=$desktop_job_token
    desktop_job_pid "$info" || fail "owned desktop job did not report a single PID"
    pid=$REPLY
    desktop_status_file "$desktop_label"
    status_file=$REPLY
    if [[ ! -e "$status_file" ]]; then
        print -u2 -- "Desktop: running; no bounded frame report from its presenter yet"
        return 2
    fi
    if ! desktop_frame_snapshot "$status_file" "$pid" "$token"; then
        print -u2 -- "Desktop: running; waiting for a current frame report"
        return 2
    fi
    snapshot=$REPLY
    local display_phase=''
    for field in phase renderer scene canvas attempted presented issue; do
        value=$(/usr/bin/plutil -extract "$field" raw -expect string -o - - 2>/dev/null <<< "$snapshot") || continue
        [[ "$value" != *[[:cntrl:]]* ]] || continue
        case "$field" in
            phase) print -r -- "Desktop: $value"; display_phase=$value ;;
            renderer) print -r -- "Renderer: $value" ;;
            scene) print -r -- "Scene: $value" ;;
            canvas) print -r -- "Display frame sizes: $value" ;;
            attempted) print -r -- "Last render result (UTC): $value" ;;
            presented) print -r -- "Last good frame (UTC): $value" ;;
            issue) print -r -- "Latest failure: $value" ;;
        esac
    done
    [[ "$display_phase" == displaying ]]
}

# An idle fileless helper has no Xplanet renderer child. The owned GUI job,
# rather than searching for helper process names, supplies its running status.
desktop_status() {
    local listing job_info desktop_label
    desktop_find_loaded_slot || return 2
    desktop_label=$REPLY
    listing=$(xplanet_pids) || return $?
    if [[ -n "$listing" ]]; then
        print -r -- "$listing"
    elif [[ -f "${HOME:-}/Library/LaunchAgents/$desktop_label.plist" ]] &&
        command -v launchctl >/dev/null; then
        desktop_agent_paths read
        if job_info=$(launchctl print "$desktop_domain/$desktop_label" 2>/dev/null) &&
            desktop_job_reports_running "$job_info" && desktop_job_owned "$job_info" &&
            [[ "$REPLY" == "$project_root" ]]; then
            print -r -- "$desktop_label"
        fi
    fi
    return 0
}

xplanet_pids() {
    local listing result pid name pattern character
    local -a names=(xplanet)
    if v2_desktop_requested; then
        names=(xplanet2)
    elif [[ -f "$project_root/config/xp.def" ]]; then
        # Personal shell configuration is intentionally executable. Stop still
        # works without it; normal and configured binary names are sufficient.
        local XPLANET_BIN=''
        source "$project_root/config/xp.def"
        if [[ -n "$XPLANET_BIN" ]]; then
            names+=("${XPLANET_BIN:t}" "${XPLANET_BIN:A:t}")
        fi
    fi
    # Immutable scene metadata is data, not authority to signal arbitrary
    # process names. launchd stops its own selected renderer during bootout.
    local -A seen
    for name in ${(u)names}; do
        # pgrep takes an ERE even with -x; configured names are literal.
        pattern=''
        for character in ${(s::)name}; do
            case "$character" in
                ('.'|'['|']'|'('|')'|'{'|'}'|'*'|'+'|'?'|'^'|'$'|'|'|'\')
                    pattern+="\\$character" ;;
                (*) pattern+="$character" ;;
            esac
        done
        listing=$(pgrep -u "$EUID" -x "$pattern")
        result=$?
        (( result == 1 )) && continue
        (( result == 0 )) || return 2
        for pid in ${(f)listing}; do
            [[ "$pid" == <-> ]] || return 2
            if [[ -z "${seen[$pid]:-}" ]]; then
                print -- "$pid"
                seen[$pid]=1
            fi
        done
    done
}

_stop_xplanet() {
    local listing pid remaining attempt kill_bin job_info job_error=0 desktop_label
    local -a loaded_slots=()
    kill_bin=$(whence -p kill) || fail "cannot locate the PID-specific kill command"
    [[ "$kill_bin" == /* && -x "$kill_bin" ]] ||
        fail "cannot use the PID-specific kill command"
    # Remove the managed job before broad termination so a queued start cannot
    # recreate it. No KeepAlive or background supervisor respawns the renderer.
    # Check both slots before changing either. This also recovers an
    # interrupted handoff with two recognized registrations.
    for desktop_label in local.xplanet.desktop local.xplanet.desktop.alt; do
        desktop_agent_paths read
        if job_info=$(launchctl print "$desktop_domain/$desktop_label" 2>/dev/null); then
            desktop_job_owned "$job_info" ||
                fail "ownership of $desktop_domain/$desktop_label could not be verified; no job was stopped. Inspect it with: launchctl print $desktop_domain/$desktop_label. See Disable desktop automation in docs/management.md."
            loaded_slots+=("$desktop_label")
        fi
    done
    for desktop_label in "${loaded_slots[@]}"; do
        desktop_agent_paths read
        job_info=$(launchctl print "$desktop_domain/$desktop_label" 2>/dev/null) || continue
        desktop_job_owned "$job_info" ||
            fail "$desktop_domain/$desktop_label changed before stop and was left untouched. Inspect it with: launchctl print $desktop_domain/$desktop_label. See Disable desktop automation in docs/management.md."
        if launchctl bootout "$desktop_domain/$desktop_label"; then
            for ((attempt = 0; attempt < 20; attempt++)); do
                launchctl print "$desktop_domain/$desktop_label" >/dev/null 2>&1 || break
                sleep 0.25
            done
            launchctl print "$desktop_domain/$desktop_label" >/dev/null 2>&1 && job_error=1
        else
            job_error=1
        fi
    done
    listing=$(xplanet_pids) || fail "could not inspect this user's Xplanet processes"
    if [[ -z "$listing" ]]; then
        (( job_error == 0 )) || fail "Xplanet processes stopped, but desktop job removal failed; inspect the loaded registration with launchctl print before starting again (see docs/management.md)"
        [[ "${1:-}" == quiet ]] ||
            interactive_note "No Xplanet display for this user is running."
        return 0
    fi
    for pid in ${(f)listing}; do
        if ! "$kill_bin" -TERM "$pid"; then
            "$kill_bin" -0 "$pid" 2>/dev/null &&
                fail "could not stop Xplanet process $pid"
        fi
    done
    for ((attempt = 0; attempt < 20; attempt++)); do
        remaining=$(xplanet_pids) || fail "could not verify that Xplanet stopped"
        [[ -z "$remaining" ]] && break
        sleep 0.25
    done
    [[ -z "$remaining" ]] || fail "Xplanet is still running after stop"
    (( job_error == 0 )) || fail "Xplanet processes stopped, but desktop job removal failed; inspect the loaded registration with launchctl print before starting again (see docs/management.md)"
    [[ "${1:-}" == quiet ]] || interactive_note "Xplanet display stopped."
}

# Operates only between two fixed owned launchd slots, under desktop_lifecycle.
# Return safely if the candidate never presents a complete first batch;
# a candidate receipt is not accepted for another PID or launch generation.
desktop_handoff_transaction() (
    local incumbent=$1 incumbent_info=$2 incumbent_root=$3
    local candidate=local.xplanet.desktop.alt token desktop_label
    local expected_renderer expected_scene=${V2_REACTIVE:-${V2_SCENE:-}}
    expected_renderer=$(
        desktop_configure_helper_transport
        desktop_frame_renderer
        print -r -- "$REPLY"
    ) || fail "could not resolve the renderer for desktop handoff"
    [[ "$expected_renderer" == /* && "$expected_scene" == /* ]] ||
        fail "no verified renderer or scene for desktop handoff"
    [[ "$incumbent" == "$candidate" ]] && candidate=local.xplanet.desktop
    desktop_label_valid "$incumbent" || fail "invalid incumbent desktop slot"
    local incumbent_token=$desktop_job_token incumbent_pid
    desktop_job_pid "$incumbent_info" || fail "incumbent desktop has no verified PID"
    incumbent_pid=$REPLY
    token=$(/usr/bin/uuidgen) || fail "could not generate desktop handoff identity"
    token=${token:l}
    desktop_token_valid "$token" || fail "invalid generated desktop handoff identity"
    desktop_label=$candidate
    desktop_agent_prepare restart "$token" || return $?
    desktop_agent_paths read
    local candidate_plist=$desktop_plist candidate_fingerprint
    candidate_fingerprint=$(desktop_plist_fingerprint "$candidate_plist") ||
        fail "could not verify the replacement desktop file; the current desktop was left running"
    desktop_status_file "$candidate"
    local status_file=$REPLY candidate_pid='' info='' snapshot='' phase=''
    local armed=false keep_candidate=false
    cleanup_candidate() {
        [[ "$armed" == true && "$keep_candidate" == false ]] || return 0
        local desktop_label=$candidate owned attempt
        desktop_agent_paths read
        owned=$(launchctl print "$desktop_domain/$candidate" 2>/dev/null) || owned=''
        if [[ -z "$owned" ]]; then
            # The helper independently requires launchctl's missing-service
            # status; empty output alone does not establish absence.
            desktop_retire_plist "$candidate" "$candidate_plist" "$project_root" "$token" "$candidate_fingerprint" ||
                print -u2 -- "Could not retire the unregistered candidate file; it was left untouched."
            return 0
        fi
        desktop_job_owned "$owned" && [[ "$REPLY" == "$project_root" &&
            "$desktop_job_path" == "$candidate_plist" && "$desktop_job_token" == "$token" ]] ||
            { print -u2 -- "Candidate ownership changed; left it untouched."; return 0; }
        launchctl bootout "$desktop_domain/$candidate" || {
            print -u2 -- "Could not remove the candidate slot; use stop to resolve it."
            return 0
        }
        for ((attempt = 0; attempt < 20; attempt++)); do
            launchctl print "$desktop_domain/$candidate" >/dev/null 2>&1 || break
            sleep 0.25
        done
        desktop_retire_plist "$candidate" "$candidate_plist" "$project_root" "$token" "$candidate_fingerprint" ||
            print -u2 -- "Could not retire the candidate LaunchAgent file; it was left untouched."
    }
    trap 'cleanup_candidate' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    trap 'exit 129' HUP
    armed=true
    launchctl bootstrap "$desktop_domain" "$candidate_plist" ||
        fail "replacement registration failed; the current desktop was left running"
    info=$(launchctl print "$desktop_domain/$candidate" 2>/dev/null) &&
        desktop_job_owned "$info" && [[ "$REPLY" == "$project_root" &&
        "$desktop_job_path" == "$candidate_plist" && "$desktop_job_token" == "$token" ]] ||
        fail "replacement registration could not be verified; the current desktop was left running"
    launchctl kickstart "$desktop_domain/$candidate" ||
        fail "replacement could not start; the current desktop was left running"
    local -F SECONDS=0
    while (( SECONDS < ${4:-60} )); do
        if info=$(launchctl print "$desktop_domain/$candidate" 2>/dev/null) &&
            desktop_job_owned "$info" && [[ "$REPLY" == "$project_root" &&
                "$desktop_job_path" == "$candidate_plist" && "$desktop_job_token" == "$token" ]] &&
            desktop_job_reports_running "$info" && desktop_job_pid "$info"; then
            candidate_pid=$REPLY
            if desktop_replacement_snapshot "$status_file" "$candidate_pid" "$token" \
                "$expected_renderer" "$expected_scene"; then
                snapshot=$REPLY
                phase=$(/usr/bin/plutil -extract phase raw -expect string -o - - 2>/dev/null <<< "$snapshot") || phase=''
                [[ "$phase" != displaying ]] || break
                if [[ "$phase" == "waiting for a good frame" ]]; then
                    local issue
                    issue=$(/usr/bin/plutil -extract issue raw -expect string -o - - 2>/dev/null <<< "$snapshot") || issue=''
                    [[ "$issue" != *[[:cntrl:]]* ]] || issue=''
                    [[ -z "$issue" ]] || print -ru2 -- "Replacement render: $issue"
                    fail "replacement failed to draw every display; the current desktop was left running"
                fi
            fi
        fi
        sleep 0.25
    done
    [[ "$phase" == displaying && -n "$candidate_pid" ]] ||
        fail "replacement did not acknowledge a complete first frame batch; the current desktop was left running"

    # Verify both jobs again at the switch. No broad PID/name kill is used.
    info=$(launchctl print "$desktop_domain/$candidate" 2>/dev/null) &&
        desktop_job_owned "$info" && [[ "$REPLY" == "$project_root" && "$desktop_job_token" == "$token" ]] &&
        desktop_job_reports_running "$info" && desktop_job_pid "$info" && [[ "$REPLY" == "$candidate_pid" ]] ||
        fail "replacement ownership or process changed; the current desktop was left running"
    desktop_label=$incumbent
    desktop_agent_paths read
    info=$(launchctl print "$desktop_domain/$incumbent" 2>/dev/null) &&
        desktop_job_owned "$info" && [[ "$REPLY" == "$incumbent_root" && "$desktop_job_token" == "$incumbent_token" ]] &&
        desktop_job_reports_running "$info" && desktop_job_pid "$info" && [[ "$REPLY" == "$incumbent_pid" ]] ||
        fail "incumbent ownership or process changed; no old desktop was stopped"
    local incumbent_path=$desktop_job_path incumbent_fingerprint
    incumbent_fingerprint=$(desktop_plist_fingerprint "$incumbent_path") ||
        fail "could not verify the old desktop file; the current desktop was left running"
    desktop_replacement_snapshot "$status_file" "$candidate_pid" "$token" \
        "$expected_renderer" "$expected_scene" &&
        [[ "$(/usr/bin/plutil -extract phase raw -expect string -o - - 2>/dev/null <<< "$REPLY")" == displaying ]] ||
        fail "replacement frame acknowledgement changed; the current desktop was left running"
    # Once bootout is attempted, preserve the verified replacement on ambiguous
    # failure: the original may have stopped asynchronously.
    keep_candidate=true
    launchctl bootout "$desktop_domain/$incumbent" ||
        fail "could not confirm the old desktop stopped; retained the verified replacement"
    local attempt
    for ((attempt = 0; attempt < 20; attempt++)); do
        launchctl print "$desktop_domain/$incumbent" >/dev/null 2>&1 || break
        sleep 0.25
    done
    ! launchctl print "$desktop_domain/$incumbent" >/dev/null 2>&1 ||
        fail "old desktop removal has not completed; retained the verified replacement"
    desktop_retire_plist "$incumbent" "$incumbent_path" "$incumbent_root" "$incumbent_token" "$incumbent_fingerprint" ||
        print -u2 -- "Could not retire the old desktop LaunchAgent file; the verified replacement is running."
    interactive_note "Xplanet desktop restarted after the new frame batch was ready."
)

_restart_xplanet() {
    # Render at the real display sizes before removing a working display.
    # This is a preflight, not an acknowledgement of the later launchd job.
    (
        local -a desktop_args
        desktop_command
        require_desktop_layer "the desktop job was left unchanged" native-restart || return $?
        [[ -z "${EARTH_MAP_PRE:-}" ]] || select_earth_map --check >/dev/null
    ) || return $?
    local job_info desktop_label incumbent_root
    desktop_find_loaded_slot ||
        fail "two Xplanet desktop slots are registered; use stop to resolve an interrupted handoff"
    desktop_label=$REPLY
    desktop_agent_preflight restart
    if job_info=$(launchctl print "$desktop_domain/$desktop_label" 2>/dev/null); then
        if [[ ! -e "$desktop_plist" && ! -L "$desktop_plist" &&
              "$job_info" == *"path = $desktop_plist"$'\n'* ]]; then
            desktop_agent_recover_missing "$job_info" ||
                fail "desktop plist is missing and the loaded job is unverified; refusing restart before stop"
        fi
        desktop_job_owned "$job_info" || fail "desktop job is foreign or unverified; refusing restart before stop"
        incumbent_root=$REPLY
        if v2_desktop_requested && desktop_job_reports_running "$job_info"; then
            local -a desktop_args
            desktop_command
            desktop_bind_layer "the current desktop was left running"
            local capabilities
            capabilities=$(desktop_helper_capabilities "$XPLANET_DESKTOP_HELPER") &&
                desktop_helper_supports "$capabilities" "Desktop ready generation: 1" ||
                fail "the renderer package lacks an atomic desktop handoff helper; the current desktop was left running"
            # The terminal can resolve a package that launchd's PATH cannot.
            # Preserve the verified policy-reader path before starting the candidate.
            v2_save_renderer_binding || return $?
            desktop_handoff_transaction "$desktop_label" "$job_info" "$incumbent_root" || return $?
            if [[ -n "${1:-}" ]]; then
                wallpaper_cleanup_python apply "$1" || {
                    print -u2 -- 'xplanet.sh: display restarted, but wallpaper cleanup did not complete.'
                    return 1
                }
            fi
            return 0
        fi
    fi
    local cleanup_result=0 start_result
    _stop_xplanet quiet || return $?
    if [[ -n "${1:-}" ]]; then
        wallpaper_cleanup_python apply "$1" || cleanup_result=$?
    fi
    if _start_xplanet restart native-checked; then
        if (( cleanup_result != 0 )); then
            print -u2 -- 'xplanet.sh: display restarted, but wallpaper cleanup did not complete.'
        fi
        return "$cleanup_result"
    else
        start_result=$?
        return "$start_result"
    fi
}

start_xplanet() { desktop_lifecycle _start_xplanet "$@"; }
stop_xplanet() { desktop_lifecycle _stop_xplanet "$@"; }
restart_xplanet() { desktop_lifecycle _restart_xplanet "$@"; }
