# Checks of the Homebrew formula and receipt before and after a build.
build_option_error() {
    print -u2 -r -- "xplanet.sh: $1"
    return 2
}

build_option_json() {
    local -a expectation
    [[ -z "${3:-}" ]] || expectation=(-expect "$3")
    /usr/bin/plutil -extract "$2" raw "${expectation[@]}" -o - "$1" 2>/dev/null
}

# Check Homebrew's declared rebuild requirements before advancing the launcher.
build_option_preflight_rebuild() {
    local file=$1 count index name required product_version
    local -a wanted current
    [[ "$(build_option_json "$file" formulae.0.pinned bool)" != true ]] ||
        { build_option_error 'The Xplanet formula is pinned in Homebrew; unpin it before updating.'; return 2; }
    [[ "$(build_option_json "$file" formulae.0.disabled bool)" != true ]] ||
        { build_option_error 'The Xplanet formula is disabled in Homebrew; review it before updating.'; return 2; }
    count=$(build_option_json "$file" formulae.0.requirements array) || return 0
    [[ "$count" == <-> && "$count" -le 64 ]] || return 2
    for ((index = 0; index < count; index++)); do
        name=$(build_option_json "$file" "formulae.0.requirements.$index.name" string) || continue
        [[ "$name" == macos ]] || continue
        required=$(build_option_json "$file" "formulae.0.requirements.$index.version" string) || continue
        [[ "$required" =~ '^[0-9]{1,3}(\.[0-9]{1,3}){0,2}$' ]] || continue
        product_version=$(/usr/bin/sw_vers -productVersion) ||
            { build_option_error 'Could not determine macOS version to check the Xplanet formula.'; return 2; }
        [[ "$product_version" =~ '^[0-9]{1,3}(\.[0-9]{1,3}){0,2}$' ]] || return 2
        wanted=(${(s:.:)required}) current=(${(s:.:)product_version})
        if (( 10#${current[1]:-0} * 1000000 + 10#${current[2]:-0} * 1000 + 10#${current[3]:-0} <
              10#${wanted[1]:-0} * 1000000 + 10#${wanted[2]:-0} * 1000 + 10#${wanted[3]:-0} )); then
            build_option_error "The Xplanet formula requires macOS $required or later; this Mac has $product_version. Keep the existing launcher and renderer together."
            return 2
        fi
    done
    return 0
}

# The xplanet2 formula has no build options, so its receipt records none.
verify_build_options() {
    [[ "$(build_option_json "$1" used_options array)" == 0 ]] ||
        { build_option_error 'The xplanet2 receipt records unexpected build options; inspect it before continuing.'; return 2; }
}

# The xplanet2 formula has a fixed feature set; nothing is chosen here.
review_formula() {
    local mode=$1 receipt=$2; shift 2
    [[ $# == 0 || ( $# == 1 && "$1" == --keep-options ) ||
       ( $# == 1 && "$1" == --defaults && "$mode" == install ) ]] ||
        { build_option_error 'xplanet2 has a fixed feature set; it takes no build flags.'; return 2; }
    local metadata count
    metadata=$(mktemp "${TMPDIR:-/tmp}/xplanet-v2-build-options.XXXXXXXX") || return 2
    {
        HOMEBREW_NO_AUTO_UPDATE=1 "$brew_bin" info --json=v2 --formula "$package_formula" > "$metadata" ||
            { build_option_error 'Could not read xplanet2 metadata from Homebrew.'; return 2; }
        [[ "$(build_option_json "$metadata" formulae array)" == 1 &&
           "$(build_option_json "$metadata" formulae.0.full_name)" == "$package_formula" &&
           "$(build_option_json "$metadata" formulae.0.options array)" == 0 ]] ||
            { build_option_error 'Unexpected xplanet2 formula or build options.'; return 2; }
        if [[ -n "$receipt" ]]; then
            verify_build_options "$receipt" || return 2
        fi
        if [[ "$mode" == install || "${formula_rebuild:-false}" == true ]]; then
            build_option_preflight_rebuild "$metadata" || return 2
        fi
        if [[ -t 0 && -t 1 && $# == 0 ]]; then
            local answer
            read -r "answer?Use the fixed ${package_formula:t} build profile? [y/N] " || return 3
            [[ "$answer" == [Yy] ]] || return 3
        fi
    } always {
        rm -f -- "$metadata"
    }
}

build_options_arguments() {
    local mode=$1; shift
    [[ $# == 0 || ( $# == 1 && ( "$1" == --help || "$1" == --keep-options ||
       ( "$1" == --defaults && "$mode" == install ) ) ) ]] ||
        { build_option_error "Unexpected $mode option; use $mode --help."; return 2; }
}

build_options_help() {
    cat <<'HELP'
Usage: scripts/xplanet.sh install [--homebrew-v2] [--defaults | --keep-options]
       scripts/xplanet.sh update [--homebrew-v2] [--keep-options]

Install builds the blogabe/xplanet/xplanet2 formula, then runs setup. The
formula has a fixed feature set and takes no build flags.
--homebrew-v2   With update, use the installed xplanet2 formula even if this
                checkout has no saved renderer yet. Install always uses it.
--defaults      Install without questions. Setup then prepares files without
                any refresh, job registration or desktop start.
--keep-options  Skip the confirmation of the build.

Update rebuilds when the formula recipe changes. No renderer is rebuilt on
Cancel, Ctrl-C or Ctrl-D before confirmation. Fetch and tap metadata updates
may already have occurred.
HELP
}
