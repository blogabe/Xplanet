# Native, data-only v2 launcher policy. Leave shell evaluations to v1 only.
v2_policy_binary() {
    local found="$project_root/.state/xplanet/bin/xplanet2"
    if [[ ! -x "$found" ]]; then
        found=$(whence -p xplanet2) || return 1
    fi
    [[ "$found" == /* && -f "$found" && -x "$found" && "$found" != *[[:cntrl:]]* ]] || return 1
    REPLY="${found:A}"
}

v2_desktop_requested() {
    local file
    for file in config/xplanet.toml config/launcher.toml; do
        [[ -e "$project_root/$file" || -L "$project_root/$file" ]] && return 0
    done
    v2_policy_binary
}

v2_load_policy() {
    local rows key value watch_path
    v2_policy_binary || fail "install the packaged xplanet2 to use TOML settings"
    XPLANET_BIN="$REPLY"
    V2_SCENE=''
    V2_LIVE=''
    V2_REACTIVE=''
    V2_WATCH=''
    EARTH_MAP_PRE=stock
    local -A seen
    rows=$("$XPLANET_BIN" --launcher-policy "$project_root") ||
        fail "could not read launcher.toml; no legacy config will be used"
    while IFS=$'\t' read -r key value; do
        [[ -n "$value" && "$value" != *[[:cntrl:]]* && ( "$key" == watch || -z "${seen[$key]:-}" ) ]] ||
            fail "invalid native launcher policy result"
        case "$key" in
            scene) V2_SCENE="$project_root/$value" ;;
            live) V2_LIVE="$value" ;;
            reactive) V2_REACTIVE="$project_root/$value" ;;
            monthly_set) EARTH_MAP_PRE="$value" ;;
            renderer) XPLANET_BIN="$value" ;;
            watch)
                watch_path="$project_root/$value"
                [[ "${watch_path:A}" == "$project_root/"* &&
                   ( ! -e "$watch_path" || -f "$watch_path" ) ]] ||
                    fail "launcher.toml watch path must remain inside the project"
                V2_WATCH+="${V2_WATCH:+$'\n'}$value"
                ;;
            *) fail "unknown native launcher policy field" ;;
        esac
        seen[$key]=1
    done <<< "$rows"
    [[ -n "$V2_SCENE" && ( "$V2_LIVE" == true || "$V2_LIVE" == false ) ]] ||
        fail "incomplete native launcher policy result"
    [[ -f "$XPLANET_BIN" && -x "$XPLANET_BIN" && "$XPLANET_BIN" == /* ]] ||
        fail "the renderer configured in launcher.toml is not executable"
}

v2_desktop_command() {
    v2_load_policy
    [[ -f "$V2_SCENE" && ! -L "$V2_SCENE" && "${V2_SCENE:A}" == "$V2_SCENE" ]] ||
        fail "missing or linked TOML scene: $V2_SCENE"
    if [[ -n "$V2_REACTIVE" ]]; then
        [[ -f "$V2_REACTIVE" && ! -L "$V2_REACTIVE" && "${V2_REACTIVE:A}" == "$V2_REACTIVE" ]] ||
            fail "missing or linked reactive policy: $V2_REACTIVE"
        desktop_args=(--reactive "$V2_REACTIVE")
        return 0
    fi
    desktop_args=(--scene "$V2_SCENE" --project-root "$project_root")
    if [[ "$V2_LIVE" == true ]]; then
        desktop_args+=(--live)
    fi
}
