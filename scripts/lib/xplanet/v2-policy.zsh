# Native, data-only v2 launcher policy. Leave shell evaluations to v1 only.
v2_executable_path() {
    [[ "$1" == /* && "$1" != *[[:cntrl:]]* && -f "$1" && -x "$1" ]]
}

v2_private_state() {
    local current="$project_root" part
    local -A metadata
    zmodload zsh/stat || return 1
    for part in .state xplanet; do
        current="$current/$part"
        if [[ ! -e "$current" && ! -L "$current" && "${1:-}" == create ]]; then
            mkdir -m 700 -- "$current" ||
                [[ -d "$current" && ! -L "$current" ]] || return 1
        fi
        [[ -d "$current" && ! -L "$current" && -O "$current" ]] || return 1
        zstat -LH metadata -- "$current" || return 1
        (( (metadata[mode] & 8#22) == 0 )) || return 1
    done
}

# The binding is a literal executable path, not a shell definition. Preserve
# package-level symlinks so upgrading Homebrew need not rewrite this file.
v2_policy_binary() {
    local found="$project_root/.state/xplanet/bin/xplanet2"
    local binding="$project_root/.state/xplanet/renderer.path" python_bin
    local LC_ALL=C
    local -A metadata
    if [[ -e "$binding" || -L "$binding" ]]; then
        v2_private_state && [[ -f "$binding" && ! -L "$binding" && -O "$binding" ]] ||
            fail "unsafe $binding; review the local renderer binding"
        zstat -LH metadata -- "$binding" || fail "cannot inspect $binding"
        (( (metadata[mode] & 8#7777) == 8#600 && metadata[size] <= 4096 )) &&
            IFS= read -r found < "$binding" && (( metadata[size] == ${#found} + 1 )) ||
                fail "invalid $binding; review the local renderer binding"
        v2_executable_path "$found" ||
            fail "the bound v2 executable is unavailable; review $binding and rerun setup"
    elif [[ -n "${XPLANET_V2_MANAGED_BIN:-}" ]]; then
        found=$XPLANET_V2_MANAGED_BIN
    elif ! v2_executable_path "$found"; then
        local candidate
        found=''
        for candidate in /opt/homebrew/bin/xplanet2 /usr/local/bin/xplanet2 "${HOME:-}/.homebrew/bin/xplanet2"; do
            if v2_executable_path "$candidate"; then found="$candidate"; break; fi
        done
        if [[ -z "$found" ]]; then
            found=$(whence -p xplanet2) || found=''
        fi
        if ! v2_executable_path "$found" && [[ -f "$project_root/config/launcher.toml" ]]; then
            # Only bootstrap a deliberately selected custom build when there
            # is no default parser. The binary still validates the full policy.
            python_bin=$("$script_dir/run-totalmarker" --python-path 2>/dev/null) || return 1
            found=$("$python_bin" -I -B -c '
import os, stat, sys, tomllib
try:
    fd = os.open(sys.argv[1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError
        raw = stream.read(16385)
    if len(raw) > 16384:
        raise ValueError
    value = tomllib.loads(raw.decode("utf-8"))["renderer"]["path"]
    if not isinstance(value, str) or not value.startswith("/") or not value.isprintable():
        raise ValueError
    print(value)
except (KeyError, OSError, TypeError, ValueError):
    sys.exit(1)
' "$project_root/config/launcher.toml") || return 1
        fi
    fi
    v2_executable_path "$found" || return 1
    REPLY="$found"
}

v2_desktop_requested() {
    local file
    for file in config/xplanet.toml config/launcher.toml; do
        [[ -e "$project_root/$file" || -L "$project_root/$file" ]] && return 0
    done
    return 1
}

v2_save_renderer_binding() (
    [[ -n "${V2_POLICY_BIN:-}" ]] || return 0
    local binding="$project_root/.state/xplanet/renderer.path" temporary=''
    local -a ln_flags=(-h)
    [[ "$OSTYPE" != linux* ]] || ln_flags=(-T)
    v2_private_state create || fail "cannot use a private local renderer binding directory"
    if [[ -e "$binding" || -L "$binding" ]]; then
        v2_policy_binary && [[ "$REPLY" == "$V2_POLICY_BIN" ]] ||
            fail "v2 renderer binding changed; retry after reviewing $binding"
        return 0
    fi
    temporary=$(/usr/bin/mktemp "${binding:h}/.renderer.XXXXXXXX") ||
        fail "cannot prepare the v2 renderer binding"
    trap 'rm -f -- "$temporary"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    trap 'exit 129' HUP
    print -r -- "$V2_POLICY_BIN" > "$temporary" ||
        fail "cannot write the v2 renderer binding"
    # An exclusive hard link publishes a complete regular file without
    # replacing an existing binding.
    v2_private_state &&
        [[ ! -e "$binding" && ! -L "$binding" ]] &&
        /bin/ln "${ln_flags[@]}" -- "$temporary" "$binding" ||
        fail "cannot publish the v2 renderer binding"
)

v2_load_policy() {
    local rows key value watch_path
    v2_policy_binary || fail "install the packaged xplanet2 or set an executable renderer.path to use TOML settings"
    [[ -z "${XPLANET_V2_MANAGED_BIN:-}" || "$REPLY" == "$XPLANET_V2_MANAGED_BIN" ]] ||
        fail "existing renderer binding differs from the selected xplanet@2 keg"
    V2_POLICY_BIN="$REPLY"
    XPLANET_BIN="$REPLY"
    V2_SCENE=''
    V2_LIVE=''
    V2_REACTIVE=''
    V2_WATCH=''
    V2_PLACEMENT=''
    V2_TRANSPORT=one-shot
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
            transport) V2_TRANSPORT="$value" ;;
            monthly_set) EARTH_MAP_PRE="$value" ;;
            placement) V2_PLACEMENT="$value" ;;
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
    [[ -n "$V2_SCENE" && ( "$V2_LIVE" == true || "$V2_LIVE" == false ) &&
       "$V2_TRANSPORT" == (one-shot|warm-png|warm-rgbx) ]] ||
        fail "incomplete native launcher policy result"
    [[ -z "${XPLANET_V2_MANAGED_BIN:-}" || "$XPLANET_BIN" == "$XPLANET_V2_MANAGED_BIN" ]] ||
        fail "launcher.toml renderer.path conflicts with the selected xplanet@2 keg"
    v2_executable_path "$XPLANET_BIN" ||
        fail "the renderer configured in launcher.toml is not executable"
}

v2_desktop_command() {
    local at="${1:-}"
    local legacy="$project_root/config/desktop.scene" selector="$project_root/config/desktop-v2.scene"
    [[ ! -e "$legacy" && ! -L "$legacy" ]] ||
        fail "legacy Configurator scene selection is not supported by the TOML desktop; return to custom configuration explicitly before starting"
    v2_load_policy
    if [[ -e "$selector" || -L "$selector" ]]; then
        XPLANET_BIN=${XPLANET_BIN:A}
        V2_SCENE=$("$script_dir/run-configurator" --toml-handoff-runtime "$XPLANET_BIN") ||
            fail "TOML selection could not be verified; no custom scene was substituted"
        V2_REACTIVE=''
        desktop_args=(--scene "$V2_SCENE" --project-root "$project_root")
    elif [[ -n "$V2_REACTIVE" ]]; then
        [[ -f "$V2_REACTIVE" && ! -L "$V2_REACTIVE" && "${V2_REACTIVE:A}" == "$V2_REACTIVE" ]] ||
            fail "missing or linked reactive policy: $V2_REACTIVE"
        desktop_args=(--reactive "$V2_REACTIVE")
    else
        [[ -f "$V2_SCENE" && ! -L "$V2_SCENE" && "${V2_SCENE:A}" == "$V2_SCENE" ]] ||
            fail "missing or linked TOML scene: $V2_SCENE"
        desktop_args=(--scene "$V2_SCENE" --project-root "$project_root")
        if [[ -z "$at" && "$V2_LIVE" == true ]]; then
            desktop_args+=(--live)
        fi
    fi
    if [[ -n "$at" ]]; then
        desktop_args+=(--at "$at")
    fi
}
