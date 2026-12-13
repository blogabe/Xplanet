# Private zsh helpers, sourced by xplanet.sh after root discovery.

install_failed() {
    print -u2 -- "xplanet.sh install: $1"
    exit 1
}

# --defaults is limited to the chosen recipe and non-destructive preparation.
# Do not send automatic "yes" answers through guided setup or Homebrew.
install_brew() {
    if [[ "${install_defaults:-false}" == true ]]; then
        HOMEBREW_NO_ASK=1 GIT_TERMINAL_PROMPT=0 "$brew_bin" "$@" </dev/null
    else
        "$brew_bin" "$@"
    fi
}

# brew formula is a developer command and can persistently enable developer
# mode. Read the known tap's recipe without running a developer command.
install_formula_path() {
    local root directory name=$1
    root=$(HOMEBREW_NO_AUTO_UPDATE=1 install_brew --repository blogabe/xplanet) || return 1
    [[ "$root" == /* && -d "$root" ]] || return 1
    for directory in "$root/Formula" "$root/HomebrewFormula" "$root"; do
        [[ -d "$directory" ]] || continue
        local candidate="$directory/$name"
        [[ -e "$candidate" || -L "$candidate" ]] || continue
        [[ -f "$candidate" && ! -L "$candidate" && "${candidate:A}" == "${root:A}/"* ]] || return 1
        print -r -- "$candidate"
        return 0
    done
    return 1
}

install_xplanet() {
    local brew_bin prefix installed package_formula=blogabe/xplanet/xplanet package_binary=xplanet
    local fresh_v2=false install_defaults=false
    local -a setup_args
    if [[ "${local_package:-v1}" == v2 && "${1:-}" == --defaults ]]; then
        install_defaults=true
        setup_args=(--defaults)
    fi
    if [[ "${local_package:-v1}" == v2 ]]; then
        if ! v2_desktop_requested; then
            v2_fresh_checkout || fail "create a reviewed v2 TOML configuration before migrating this 1.6.2 setup"
            fresh_v2=true
        fi
        package_formula="blogabe/xplanet/${local_v2_formula:-xplanet2}"
        package_binary=xplanet2
    elif v2_desktop_requested; then
        fail "this checkout uses v2 TOML; explicitly select --homebrew-v2 or use setup for a custom renderer"
    fi
    if [[ "$package_binary" == xplanet ]]; then
        # v2 no longer includes legacy templates. Stop before touching Homebrew
        # unless this checkout already has a usable legacy config or template.
        local legacy legacy_path
        for legacy in xp.def xp.conf; do
            legacy_path="$project_root/config/$legacy"
            [[ -e "$legacy_path" || -L "$legacy_path" ]] || legacy_path="$legacy_path.example"
            [[ -f "$legacy_path" && ! -L "$legacy_path" ]] ||
                fail "config/$legacy is missing or not a regular file. To install 1.6.2, use a separate 1.6.2 checkout with its own configuration. For v2, use a clean checkout or follow docs/launcher-config-migration.md."
        done
    fi
    brew_bin=$(command -v brew) || fail "Homebrew is required for install"
    [[ "$brew_bin" == /* && -x "$brew_bin" ]] || fail "Homebrew must be an executable on PATH"
    # Refuse a cross-keg request before brew can build/link anything. Setup
    # honors an existing private renderer binding and will not replace it.
    local binding="$project_root/.state/xplanet/renderer.path"
    if [[ "$package_binary" == xplanet2 && ( -e "$binding" || -L "$binding" ) ]]; then
        local selected_prefix selected_renderer
        if ! v2_policy_binary; then
            install_failed 'Cannot verify the saved renderer binding. Nothing was installed; see Switch Homebrew variants in docs/management.md.'
        fi
        selected_renderer="${REPLY:A}"
        if ! selected_prefix=$(HOMEBREW_NO_AUTO_UPDATE=1 "$brew_bin" --prefix --installed "$package_formula" 2>/dev/null) ||
           ! v2_homebrew_package_layout "$selected_prefix" ||
           [[ "${selected_prefix:A}/libexec/bin/xplanet2" != "$selected_renderer" ]]; then
            install_failed 'The selected formula differs from the saved renderer. Nothing was installed. Use update to keep your current renderer, or follow Switch Homebrew variants in docs/management.md.'
        fi
    fi
    install_renderer "$@" || return $?
    if [[ "${local_package:-v1}" == v2 ]]; then
        prefix=$(HOMEBREW_NO_AUTO_UPDATE=1 "$brew_bin" --prefix --installed "$package_formula") ||
            install_failed 'Could not locate the installed xplanet2 keg.'
        v2_homebrew_package_layout "$prefix" ||
            install_failed 'The xplanet2 keg is missing its private renderer or presenter layout.'
        [[ "$(build_option_json "$prefix/INSTALL_RECEIPT.json" source.tap)" == blogabe/xplanet &&
           "$(build_option_json "$prefix/INSTALL_RECEIPT.json" source.path)" == */"${package_formula:t}.rb" ]] ||
            install_failed 'The xplanet2 receipt does not match the selected formula.'
        install_v2_scene_preflight "$prefix/bin/xplanet2" "$package_formula" || return $?
        install_select_python || return $?
        if [[ "$fresh_v2" == true ]]; then
            v2_initialize_stock_policy || return $?
        fi
        XPLANET_V2_MANAGED_BIN="$prefix/bin/$package_binary" "$script_dir/xp-setup.sh" "${setup_args[@]}"
        return $?
    fi
    install_select_python || return $?
    prefix=$("$brew_bin" --prefix "$package_formula") ||
        install_failed "Could not locate the installed Xplanet formula."
    [[ "$prefix" == /* ]] || install_failed "Homebrew returned a non-absolute Xplanet prefix."
    installed="$prefix/bin/xplanet"
    [[ -x "$installed" ]] || install_failed "Homebrew Xplanet binary is not executable at $installed."
    print -- "Xplanet and Python installation steps finished. Continuing to setup."
    XPLANET_INSTALLED_BIN="$installed" "$script_dir/xp-setup.sh" "${setup_args[@]}"
}

install_select_python() {
    if [[ "$install_defaults" == false && -t 0 && -t 1 ]]; then
        load_helpers python-runtime
        if (( ${+TOTALMARKER_PYTHON} )); then
            "$script_dir/run-totalmarker" --python-path || return
            print -- 'Using explicit TOTALMARKER_PYTHON; no provider selection changed.'
        else
            python_choose_runtime || return
        fi
    else
        install_python
    fi
}

# A valid Homebrew receipt does not mean the installed executable can read the
# scenes this launcher uses. Exercise only the parser before setup creates any
# configuration, selects Python or starts a job. Do not upgrade behind the user.
install_v2_scene_preflight() (
    local renderer=$1 formula=$2 scratch executable="${1:A}" choice=--homebrew-v2
    [[ "$formula" != */xplanet2-cspice ]] || choice=--homebrew-v2-cspice
    scratch=$(/usr/bin/mktemp -d "${TMPDIR:-/tmp}/xplanet-install-scene.XXXXXXXX") ||
        install_failed 'Could not create a temporary compatibility scene.'
    trap 'rm -rf -- "$scratch"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    trap 'exit 129' HUP
    scratch=${scratch:A}
    mkdir -- "$scratch/markers" "$scratch/fonts" &&
        /bin/cp -- "${executable:h:h}/share/xplanet/fonts/FreeMonoBold.ttf" "$scratch/fonts/" &&
        print -r -- '0 0 "Accent" color=0xffffff fontrole=accent' > "$scratch/markers/accent" ||
        install_failed 'Could not stage the compatibility marker and packaged font.'
    cat > "$scratch/compatibility.toml" <<'SCENE' ||
schema_version = 1
[target]
body = "earth"
[camera]
projection = "orthographic"
[clock]
utc = "2026-11-25T12:00:00Z"
[maps]
solid_rgb = [40, 90, 120]
[layers]
markers = ["markers/accent", "markers/absent"]
[label]
font = "fonts/FreeMonoBold.ttf"
offset = "+10-10"
color_rgb = [255, 255, 255]
size = 14
accent_size_offset = 4
[output]
width = 64
height = 64
SCENE
        install_failed 'Could not write a temporary compatibility scene.'
    # Scene-size checks TOML only; validation also parses the marker row.
    local report
    if ! report=$("$renderer" --validate --scene "$scratch/compatibility.toml" --project-root "$scratch") ||
       [[ ! "$report" =~ '"valid"[[:space:]]*:[[:space:]]*true' ]]; then
        local advice="Run 'brew update && brew upgrade $formula', then run './scripts/xplanet.sh install $choice' from this checkout."
        [[ "$choice" != --homebrew-v2-cspice ]] ||
            advice='Follow Switch Homebrew variants in docs/management.md and use the canonical xplanet2 formula.'
        install_failed "The installed ${formula:t} cannot validate the accent-label scene required by this launcher. Use xplanet2 2.2.4 or later. No setup files or jobs were changed. $advice"
    fi
)

install_renderer() {
    local package_formula="${package_formula:-blogabe/xplanet/xplanet}"
    local formula_file="${package_formula:t}.rb"
    install_brew tap blogabe/xplanet || install_failed "Could not add the Xplanet tap."
    if [[ "$package_formula" == blogabe/xplanet/xplanet2-cspice ]] &&
       ! install_formula_path "$formula_file" >/dev/null; then
        install_failed 'The old xplanet2-cspice recipe is unavailable. On the full-profile tap use xplanet2; see Switch Homebrew variants in docs/management.md.'
    fi
    # The build menu loads the formula before install can grant item trust.
    install_brew trust --formula "$package_formula" ||
        install_failed "Could not trust the Xplanet formula; this Homebrew may not support 'brew trust --formula'."
    local prefix='' receipt='' formula_path='' formula_hash='' build_options_changed=false
    local -a build_options
    load_helpers build-options
    prefix=$(HOMEBREW_NO_AUTO_UPDATE=1 "$brew_bin" --prefix --installed "$package_formula" 2>/dev/null) || prefix=''
    if [[ -n "$prefix" ]]; then
        [[ "$prefix" == /* && -f "$prefix/INSTALL_RECEIPT.json" ]] ||
            install_failed 'Existing Xplanet has no readable Homebrew receipt; use setup to keep it or review migration manually.'
        receipt="$prefix/INSTALL_RECEIPT.json"
    fi
    if [[ -z "$receipt" ]]; then
        formula_path=$(install_formula_path "$formula_file") ||
            install_failed 'Could not locate the formula being reviewed.'
        [[ "$formula_path" == /* && -f "$formula_path" ]] || install_failed 'Homebrew returned an invalid formula path.'
        formula_hash=$(shasum -a 256 < "$formula_path") || install_failed 'Could not read the formula being reviewed.'
    fi
    if [[ -n "$receipt" && $# == 0 ]]; then
        choose_build_options update "$receipt" || return $?
    else
        choose_build_options install "$receipt" "$@" || return $?
    fi
    if [[ -n "$receipt" ]]; then
        [[ "$build_options_changed" == false ]] ||
            { print -u2 -- 'Existing build choices are kept by this workflow. Use Homebrew directly to change them; no renderer was rebuilt.'; return 2; }
        print -- 'Keeping the installed renderer. Use update to check for a new formula.'
        return 0
    fi
    [[ -f "$formula_path" && "$(shasum -a 256 < "$formula_path")" == "$formula_hash" ]] ||
        install_failed 'The formula changed during review; run install again.'
    HOMEBREW_NO_AUTO_UPDATE=1 install_brew install --formula --build-from-source "$package_formula" \
        "${build_options[@]}" || install_failed "Could not build Xplanet from the tap source."
    prefix=$(HOMEBREW_NO_AUTO_UPDATE=1 "$brew_bin" --prefix --installed "$package_formula") ||
        install_failed 'Could not find the new renderer receipt.'
    [[ -f "$prefix/.brew/$formula_file" && "$(shasum -a 256 < "$prefix/.brew/$formula_file")" == "$formula_hash" ]] ||
        install_failed 'The installed formula differs from the reviewed recipe; inspect Homebrew before continuing.'
    verify_build_options "$prefix/INSTALL_RECEIPT.json" || return 2
}

install_python() {
    install_brew install python || install_failed "Could not install Homebrew Python."
}
