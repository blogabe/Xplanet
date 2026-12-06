# Private zsh helpers, sourced by xplanet.sh after root discovery.

install_failed() {
    print -u2 -- "xplanet.sh install: $1"
    exit 1
}

install_xplanet() {
    local brew_bin prefix installed package_formula=blogabe/xplanet/xplanet package_binary=xplanet
    local fresh_v2=false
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
    brew_bin=$(command -v brew) || fail "Homebrew is required for install"
    [[ "$brew_bin" == /* && -x "$brew_bin" ]] || fail "Homebrew must be an executable on PATH"
    install_renderer "$@" || return $?
    if [[ -t 0 && -t 1 ]]; then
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
    if [[ "${local_package:-v1}" == v2 ]]; then
        prefix=$(HOMEBREW_NO_AUTO_UPDATE=1 "$brew_bin" --prefix --installed "$package_formula") ||
            install_failed 'Could not locate the installed xplanet2 keg.'
        v2_homebrew_package_layout "$prefix" ||
            install_failed 'The xplanet2 keg is missing its private renderer or presenter layout.'
        [[ "$(build_option_json "$prefix/INSTALL_RECEIPT.json" source.tap)" == blogabe/xplanet &&
           "$(build_option_json "$prefix/INSTALL_RECEIPT.json" source.path)" == */"${package_formula:t}.rb" ]] ||
            install_failed 'The xplanet2 receipt does not match the selected formula.'
        if [[ "$fresh_v2" == true ]]; then
            v2_initialize_stock_policy || return $?
        fi
        XPLANET_V2_MANAGED_BIN="$prefix/bin/$package_binary" "$script_dir/xp-setup.sh"
        return $?
    fi
    prefix=$("$brew_bin" --prefix "$package_formula") ||
        install_failed "Could not locate the installed Xplanet formula."
    [[ "$prefix" == /* ]] || install_failed "Homebrew returned a non-absolute Xplanet prefix."
    installed="$prefix/bin/xplanet"
    [[ -x "$installed" ]] || install_failed "Homebrew Xplanet binary is not executable at $installed."
    print -- "Xplanet and Python installation steps finished. Continuing to setup."
    XPLANET_INSTALLED_BIN="$installed" "$script_dir/xp-setup.sh"
}

install_renderer() {
    local package_formula="${package_formula:-blogabe/xplanet/xplanet}"
    local formula_file="${package_formula:t}.rb"
    "$brew_bin" tap blogabe/xplanet || install_failed "Could not add the Xplanet tap."
    # The build menu loads the formula before install can grant item trust.
    "$brew_bin" trust --formula "$package_formula" ||
        install_failed "Could not trust the Xplanet formula; this Homebrew may not support 'brew trust --formula'."
    local prefix='' receipt='' formula_path='' formula_hash='' build_options_changed=false
    local -a build_options
    load_helpers build-options
    prefix=$(HOMEBREW_NO_AUTO_UPDATE=1 "$brew_bin" --prefix --installed "$package_formula" 2>/dev/null)
    if [[ -n "$prefix" ]]; then
        [[ "$prefix" == /* && -f "$prefix/INSTALL_RECEIPT.json" ]] ||
            install_failed 'Existing Xplanet has no readable Homebrew receipt; use setup to keep it or review migration manually.'
        receipt="$prefix/INSTALL_RECEIPT.json"
    fi
    if [[ -z "$receipt" ]]; then
        formula_path=$(HOMEBREW_NO_AUTO_UPDATE=1 "$brew_bin" formula "$package_formula") ||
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
    HOMEBREW_NO_AUTO_UPDATE=1 "$brew_bin" install --formula --build-from-source "$package_formula" \
        "${build_options[@]}" || install_failed "Could not build Xplanet from the tap source."
    prefix=$(HOMEBREW_NO_AUTO_UPDATE=1 "$brew_bin" --prefix --installed "$package_formula") ||
        install_failed 'Could not find the new renderer receipt.'
    [[ -f "$prefix/.brew/$formula_file" && "$(shasum -a 256 < "$prefix/.brew/$formula_file")" == "$formula_hash" ]] ||
        install_failed 'The installed formula differs from the reviewed recipe; inspect Homebrew before continuing.'
    verify_build_options "$prefix/INSTALL_RECEIPT.json" || return 2
}

install_python() {
    "$brew_bin" install python || install_failed "Could not install Homebrew Python."
}
