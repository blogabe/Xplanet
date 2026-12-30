# Native, data-only v2 launcher policy. Leave shell evaluations to v1 only.
v2_executable_path() {
    [[ "$1" == /* && "$1" != *[[:cntrl:]]* && -f "$1" && -x "$1" ]]
}

# The public Homebrew bin contains only a link to xplanet2. The actual
# executable and presenter are a private pair; neither may resolve elsewhere.
v2_homebrew_package_layout() {
    local prefix="$1" private public helper
    [[ "$prefix" == /* && "$prefix" != *[[:cntrl:]]* && -d "$prefix" ]] || return 1
    prefix=${prefix:A}
    private="$prefix/libexec/bin"
    public="$prefix/bin/xplanet2"
    helper="$private/xplanet-desktop"
    [[ "${private:A}" == "$private" && "${public:h:A}" == "${public:h}" &&
       -L "$public" && "${public:A}" == "$private/xplanet2" &&
       ! -L "$private/xplanet2" && -f "$private/xplanet2" && -x "$private/xplanet2" &&
       ! -L "$helper" && -f "$helper" && -x "$helper" &&
       ! -e "$prefix/bin/xplanet-desktop" && ! -L "$prefix/bin/xplanet-desktop" ]] ||
        return 1
    REPLY="$helper"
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
    local binding="$project_root/.state/xplanet/renderer.path"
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
    fi
    v2_executable_path "$found" || return 1
    REPLY="$found"
}

# Refuse known incompatible release versions before display side effects.
# Unrecognized version reports are not evidence of support; the normal scene
# and presenter validation still applies. Keep update and diagnostics usable.
v2_check_accent_renderer_version() {
    local report=$1 executable=$2 first version advice
    first=${report%%$'\n'*}
    [[ "$first" =~ '^Xplanet (2[.]([01][.][0-9]+|2[.][0-3]))([[:space:]]|$)' ]] || return 0
    version=$match[1]
    advice='Use the matching complete Xplanet archive or select a renderer at 2.2.4 or later, then retry.'
    if [[ "$executable" == */Cellar/xplanet2-cspice/* ]]; then
        advice='Follow Switch Homebrew variants in docs/management.md to replace the retired xplanet2-cspice formula, then retry.'
    elif [[ "$executable" == */Cellar/xplanet2/* ]]; then
        advice="Run 'brew update && brew upgrade blogabe/xplanet/xplanet2', then retry. Use './scripts/xplanet.sh diagnostics' if the launcher still selects the old binary."
    fi
    fail "renderer $version ($executable) does not support this launcher's accent labels; xplanet2 2.2.4 or later is required. $advice"
}

v2_desktop_requested() {
    local file
    for file in config/xplanet.toml config/launcher.toml; do
        [[ -e "$project_root/$file" || -L "$project_root/$file" ]] && return 0
    done
    return 1
}

# A scene selected with Xplanet 1.x is never replaced by another one silently.
v2_refuse_old_selection() {
    local old="$project_root/config/desktop.scene"
    [[ ! -e "$old" && ! -L "$old" ]] ||
        fail "config/desktop.scene selects an Xplanet 1.x scene, which this launcher cannot show. Nothing was changed. To use the current configuration instead, move that file out of config/ and keep it as a backup."
}

# Existing or ambiguous configuration always requires an explicit migration.
v2_fresh_checkout() {
    local name
    [[ -d "$project_root/config" && ! -L "$project_root/config" &&
       "${project_root:A}" == "$project_root" ]] || return 1
    for name in xp.conf xp.def xplanet.toml launcher.toml desktop.scene desktop-v2.scene; do
        [[ ! -e "$project_root/config/$name" && ! -L "$project_root/config/$name" ]] || return 1
    done
    [[ ! -e "$project_root/.state/xplanet/renderer.path" &&
       ! -L "$project_root/.state/xplanet/renderer.path" ]]
}

# Publish a complete TOML file only for the still-unconfigured checkout.
v2_initialize_stock_policy() (
    v2_fresh_checkout || fail "configuration appeared during install; no files were replaced"
    local destination="$project_root/config/launcher.toml" temporary
    local -a ln_flags=(-h)
    [[ "$OSTYPE" != linux* ]] || ln_flags=(-T)
    temporary=$(umask 077; /usr/bin/mktemp "$project_root/config/.launcher.XXXXXXXX") ||
        fail "cannot stage a stock launcher configuration"
    trap 'rm -f -- "$temporary"' EXIT
    print -rl -- 'schema_version = 1' '' '[desktop]' 'scene = "stock"' 'live = true' > "$temporary" ||
        fail "cannot write staged launcher configuration"
    v2_fresh_checkout && /bin/ln "${ln_flags[@]}" -- "$temporary" "$destination" ||
        fail "configuration appeared during install; no files were replaced"
)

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
    local rows key value watch_path managed="${XPLANET_V2_MANAGED_BIN:-}"
    v2_policy_binary || fail "install the packaged xplanet2 or place a native xplanet2 policy reader on PATH, then rerun setup"
    # The merged bin and opt/bin symlinks both refer to the same keg. Keep
    # the configured logical paths but require the same private executable.
    if [[ -n "$managed" ]]; then
        v2_executable_path "$managed" && [[ "${REPLY:A}" == "${managed:A}" ]] ||
            fail "existing renderer binding differs from the selected xplanet2 keg"
    fi
    V2_POLICY_BIN="$REPLY"
    XPLANET_BIN="$REPLY"
    V2_SCENE=''
    V2_SCENE_ROOT="$project_root"
    V2_LIVE=''
    V2_REACTIVE=''
    V2_WATCH=''
    V2_PLACEMENT=''
    V2_FIT=''
    V2_TRANSPORT=one-shot
    EARTH_MAP_PRE=stock
    local -A seen
    rows=$("$XPLANET_BIN" --launcher-policy-v1 "$project_root") ||
        fail "could not read launcher.toml with the v1 policy reader; use the matching xplanet2 build"
    local header=$'policy\t1'
    [[ "$rows" == "$header"$'\n'* ]] ||
        fail "incompatible launcher policy format; use the matching xplanet2 build"
    rows=${rows#"$header"$'\n'}
    while IFS=$'\t' read -r key value; do
        [[ -n "$value" && "$value" != *[[:cntrl:]]* && ( "$key" == watch || -z "${seen[$key]:-}" ) ]] ||
            fail "invalid native launcher policy result"
        case "$key" in
            scene)
                if [[ "$value" == stock ]]; then
                    V2_SCENE=stock
                else
                    V2_SCENE="$project_root/$value"
                fi ;;
            live) V2_LIVE="$value" ;;
            reactive) V2_REACTIVE="$project_root/$value" ;;
            transport) V2_TRANSPORT="$value" ;;
            monthly_set) EARTH_MAP_PRE="$value" ;;
            placement) V2_PLACEMENT="$value" ;;
            fit) V2_FIT="$value" ;;
            renderer) XPLANET_BIN="$value" ;;
            watch)
                watch_path="$project_root/$value"
                [[ "${watch_path:A}" == "$project_root/"* &&
                   ( ! -e "$watch_path" || -f "$watch_path" ) ]] ||
                    fail "launcher.toml watch path must remain inside the project"
                [[ -z "$V2_WATCH" ]] || V2_WATCH+=$'\n'
                V2_WATCH+="$value"
                ;;
            *) fail "unknown native launcher policy field" ;;
        esac
        seen[$key]=1
    done <<< "$rows"
    [[ -n "$V2_SCENE" && ( "$V2_LIVE" == true || "$V2_LIVE" == false ) &&
       "$V2_TRANSPORT" == (one-shot|warm-png|warm-rgbx) ]] ||
        fail "incomplete native launcher policy result"
    [[ -z "$V2_FIT" || ( "$V2_FIT" == contain && -z "$V2_PLACEMENT" && -z "$V2_REACTIVE" ) ]] ||
        fail "invalid centered-fit native launcher policy result"
    v2_executable_path "$XPLANET_BIN" ||
        fail "the renderer configured in launcher.toml is not executable"
    [[ -z "$managed" || "${XPLANET_BIN:A}" == "${managed:A}" ]] ||
        fail "launcher.toml renderer.path conflicts with the selected xplanet2 keg"
    if [[ "$V2_SCENE" == stock ]]; then
        local executable="${XPLANET_BIN:A}"
        V2_SCENE_ROOT="${executable:h:h}/share/xplanet"
        V2_SCENE="$V2_SCENE_ROOT/default.scene.toml"
        [[ -d "$V2_SCENE_ROOT" && "${V2_SCENE_ROOT:A}" == "$V2_SCENE_ROOT" &&
           -f "$V2_SCENE" && ! -L "$V2_SCENE" && "${V2_SCENE:A}" == "$V2_SCENE" ]] ||
            fail "the installed renderer has no regular stock scene; repair the package or choose a project scene"
    fi
}

# A bare update must preserve the variant. Require a saved, safe binding
# before comparing resolved paths to the two supported Brew receipts.
v2_homebrew_bound_formula() {
    local query="$1" found='' formula prefix renderer
    [[ "$query" == /* && -x "$query" &&
       -f "$project_root/.state/xplanet/renderer.path" ]] || return 1
    v2_policy_binary || return 1
    renderer="${REPLY:A}"
    for formula in blogabe/xplanet/xplanet2 blogabe/xplanet/xplanet2-cspice; do
        prefix=$(HOMEBREW_NO_AUTO_UPDATE=1 "$query" --prefix --installed "$formula" 2>/dev/null) ||
            continue
        v2_homebrew_package_layout "$prefix" || continue
        [[ "${prefix:A}/libexec/bin/xplanet2" == "$renderer" && -z "$found" ]] || continue
        [[ "$(build_option_json "$prefix/INSTALL_RECEIPT.json" source.tap)" == blogabe/xplanet &&
           "$(build_option_json "$prefix/INSTALL_RECEIPT.json" source.path)" == */"${formula:t}.rb" ]] || continue
        found="$formula"
    done
    # Homebrew may no longer resolve a retired recipe. The saved renderer
    # and the installed receipt still identify the retained historical keg.
    if [[ -z "$found" && "$renderer" == */libexec/bin/xplanet2 ]]; then
        prefix="${renderer:h:h:h}"
        if v2_homebrew_package_layout "$prefix" &&
           [[ "$(build_option_json "$prefix/INSTALL_RECEIPT.json" source.tap)" == blogabe/xplanet &&
              "$(build_option_json "$prefix/INSTALL_RECEIPT.json" source.path)" == */xplanet2-cspice.rb ]]; then
            found=blogabe/xplanet/xplanet2-cspice
        fi
    fi
    [[ -n "$found" ]] || return 1
    REPLY="$found"
}

# Native verification is authoritative for the desktop, not just a UI hint.
v2_verified_selection() {
    local reviewed selector="$project_root/config/desktop-v2.scene" raw schema='' protocol=--toml-handoff-v1
    # Receipt schema only routes the command; the native verifier remains
    # authoritative for the exact bytes, identity and dependency stamps.
    [[ -f "$selector" && ! -L "$selector" ]] || return 1
    raw=$(/usr/bin/head -c 16385 "$selector") || return 1
    if [[ -x /usr/bin/plutil ]]; then
        schema=$(print -rn -- "$raw" | /usr/bin/plutil -extract schema raw -expect integer -o - - 2>/dev/null) || schema=''
    fi
    if [[ -z "$schema" ]]; then
        # No Configurator Python dependency on the desktop path. Use a bounded
        # dispatch hint on platforms without plutil; the renderer parses JSON.
        if [[ "$raw" =~ '(^|[,{])[[:space:]]*"schema"[[:space:]]*:[[:space:]]*4[[:space:]]*[,}]' ]]; then
            schema=4
        fi
    fi
    [[ "$schema" != 4 ]] || protocol=--toml-handoff-v2
    reviewed=$("$XPLANET_BIN" "$protocol" verify "$project_root") || return 1
    [[ "$reviewed" == "$project_root/"*.toml && "$reviewed" != *[[:cntrl:]]* &&
       -f "$reviewed" && ! -L "$reviewed" && "${reviewed:A}" == "$reviewed" ]] ||
        return 1
    REPLY="$reviewed"
}

v2_desktop_command() {
    local at="${1:-}" caller="${2:-desktop}"
    V2_CONFIGURATOR_RECOVERY=false
    V2_CONFIGURATOR_RECOVERY_REASON=""
    local selector="$project_root/config/desktop-v2.scene"
    v2_refuse_old_selection
    v2_load_policy
    if [[ -e "$selector" || -L "$selector" ]]; then
        XPLANET_BIN=${XPLANET_BIN:A}
        if [[ "$caller" == configurator ]]; then
            local probe
            if probe=$( { v2_verified_selection && print -r -- "$REPLY"; } 2>&1 ); then
                REPLY="${probe##*$'\n'}"
            else
                # Keep receipt paths and arbitrary renderer stderr out of the editor.
                case "$probe" in
                    *"Could not verify the renderer executable"*)
                        V2_CONFIGURATOR_RECOVERY_REASON="The reviewed renderer executable could not be verified." ;;
                    *"Could not verify the referenced SPICE kernels"*)
                        V2_CONFIGURATOR_RECOVERY_REASON="The reviewed SPICE kernels could not be verified." ;;
                    *"Could not verify the saved scene"*|*"Could not verify the scene and its dependencies"*)
                        V2_CONFIGURATOR_RECOVERY_REASON="The saved scene or its dependencies could not be verified." ;;
                    *"Stale TOML Configurator review"*)
                        V2_CONFIGURATOR_RECOVERY_REASON="The renderer or the reviewed scene changed." ;;
                    *"Invalid TOML handoff receipt"*)
                        V2_CONFIGURATOR_RECOVERY_REASON="The saved review receipt is invalid or obsolete." ;;
                esac
                # Open a draft from the policy base or starter, never from
                # metadata in an unverified receipt. No desktop args emitted.
                V2_CONFIGURATOR_RECOVERY=true
                if [[ "$V2_SCENE_ROOT" != "$project_root" ||
                      ! -f "$V2_SCENE" || -L "$V2_SCENE" ||
                      "${V2_SCENE:A}" != "$V2_SCENE" ]]; then
                    V2_SCENE="$project_root/config/configurator-start.scene.toml"
                fi
                return 0
            fi
        else
            v2_verified_selection ||
                fail "TOML selection could not be verified; reopen the saved scene with ./scripts/xplanet.sh config and review/apply it again; no custom scene was substituted"
        fi
        V2_SCENE="$REPLY"
        V2_REACTIVE=''
        V2_SCENE_ROOT="$project_root"
        V2_REVIEW_ROOT="$project_root"
        desktop_args=(--scene "$V2_SCENE" --project-root "$V2_SCENE_ROOT")
    elif [[ -n "$V2_REACTIVE" ]]; then
        [[ -f "$V2_REACTIVE" && ! -L "$V2_REACTIVE" && "${V2_REACTIVE:A}" == "$V2_REACTIVE" ]] ||
            fail "missing or linked reactive policy: $V2_REACTIVE"
        desktop_args=(--reactive "$V2_REACTIVE")
    else
        [[ -f "$V2_SCENE" && ! -L "$V2_SCENE" && "${V2_SCENE:A}" == "$V2_SCENE" ]] ||
            fail "missing or linked TOML scene: $V2_SCENE"
        desktop_args=(--scene "$V2_SCENE" --project-root "$V2_SCENE_ROOT")
        if [[ -z "$at" && "$V2_LIVE" == true ]]; then
            desktop_args+=(--live)
        fi
    fi
    if [[ -n "$at" ]]; then
        desktop_args+=(--at "$at")
    fi
}
