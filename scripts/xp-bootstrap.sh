#!/bin/zsh
emulate -R zsh

# Invoked by xplanet.sh bootstrap; no checkout-local files are available here.
set -u

fail() {
    print -u2 -- "xplanet.sh bootstrap: $1"
    exit 2
}

(( $# >= 1 )) || fail "expected a repository branch or tag from xplanet.sh"
ref=$1
shift
package=()
case "${1:-}" in
    --homebrew-v2|--homebrew-v2-cspice|--legacy-1.6)
        package=("$1"); shift ;;
esac
if [[ "${1:-}" == --defaults ]]; then
    (( $# == 1 )) || fail "--defaults cannot be combined with build flags"
else
    for option in "$@"; do
        [[ "$option" =~ '^--(with|without)-[A-Za-z0-9-]+$' ]] || fail "unsupported install option"
    done
fi
if [[ "${package[1]:-}" == --legacy-1.6 && "$ref" == main ]]; then
    fail "main no longer contains legacy templates; use a separate 1.6.2 checkout with its own configuration"
fi
[[ "$ref" =~ '^[A-Za-z0-9][A-Za-z0-9._/-]*$' ]] || fail "invalid repository ref"
[[ "${HOME:-}" == /* && -d "$HOME" ]] || fail "HOME must be an existing absolute directory"
destination="$HOME/.xplanet"
[[ ! -e "$destination" && ! -L "$destination" ]] ||
    fail "$destination already exists; use its setup command for a configured renderer, install --homebrew-v2 for a Homebrew-backed v2 checkout, or choose the manual installation path"
brew_bin=$(command -v brew) || fail "Homebrew is required; install it from https://brew.sh first"
[[ "$brew_bin" == /* && -x "$brew_bin" ]] || fail "Homebrew must be an executable on PATH"
git_bin=$(command -v git) || fail "Git is required"
"$git_bin" check-ref-format --branch "$ref" >/dev/null || fail "invalid repository branch or tag"

# Keep an installed XP2 choice on a fresh checkout. Only the ambiguous case
# needs the global link: both kegs can exist after a failed Homebrew link.
# Explicit selections and legacy build flags retain their existing meaning.
if (( ${#package} == 0 )) && [[ $# == 0 || "$1" == --defaults ]]; then
    if cspice_prefix=$(HOMEBREW_NO_AUTO_UPDATE=1 "$brew_bin" --prefix --installed blogabe/xplanet/xplanet2-cspice 2>/dev/null); then
        [[ "$cspice_prefix" == /* && -x "$cspice_prefix/bin/xplanet2" ]] ||
            fail "the installed xplanet2-cspice keg has no executable; repair it or select a formula explicitly"
        tap_root=$(HOMEBREW_NO_AUTO_UPDATE=1 "$brew_bin" --repository blogabe/xplanet 2>/dev/null) || tap_root=''
        if [[ "$tap_root" == /* && -f "$tap_root/xplanet2.rb" &&
              ! -e "$tap_root/xplanet2-cspice.rb" && ! -e "$tap_root/Formula/xplanet2-cspice.rb" &&
              ! -e "$tap_root/HomebrewFormula/xplanet2-cspice.rb" ]]; then
            brew_prefix=$(HOMEBREW_NO_AUTO_UPDATE=1 "$brew_bin" --prefix) ||
                fail "could not identify the linked renderer"
            [[ "$brew_prefix" == /* ]] || fail "invalid Homebrew prefix"
            if [[ "$brew_prefix/bin/xplanet2" -ef "$cspice_prefix/bin/xplanet2" ]]; then
                fail "xplanet2-cspice is retired. Follow Switch Homebrew variants in the Xplanet management guide before bootstrapping with xplanet2."
            fi
            package=(--homebrew-v2)
        else
            package=(--homebrew-v2-cspice)
            if standard_prefix=$(HOMEBREW_NO_AUTO_UPDATE=1 "$brew_bin" --prefix --installed blogabe/xplanet/xplanet2 2>/dev/null); then
                brew_prefix=$(HOMEBREW_NO_AUTO_UPDATE=1 "$brew_bin" --prefix) ||
                    fail "could not identify the linked renderer; select --homebrew-v2 or --homebrew-v2-cspice"
                [[ "$brew_prefix" == /* && "$standard_prefix" == /* ]] ||
                    fail "could not identify the linked renderer; select --homebrew-v2 or --homebrew-v2-cspice"
                linked="$brew_prefix/bin/xplanet2"
                if [[ "$linked" -ef "$cspice_prefix/bin/xplanet2" ]]; then
                    :
                elif [[ "$linked" -ef "$standard_prefix/bin/xplanet2" ]]; then
                    package=(--homebrew-v2)
                else
                    fail "both Xplanet 2 formulas are installed but neither is linked; select --homebrew-v2 or --homebrew-v2-cspice"
                fi
            fi
        fi
    fi
fi

# Reserve the destination first; even an empty directory or dangling symlink
# belonging to the user must not be accepted by git clone.
mkdir -- "$destination" || fail "could not reserve $destination; nothing was installed"
print -- "Cloning Xplanet ($ref) into $destination..."
"$git_bin" clone --single-branch --branch "$ref" -- \
    https://github.com/blogabe/Xplanet.git "$destination" ||
    fail "clone failed; inspect $destination before removing it and retrying"
[[ -f "$destination/scripts/xplanet.sh" && -x "$destination/scripts/xplanet.sh" ]] ||
    fail "checkout has no executable scripts/xplanet.sh; inspect $destination"
exec "$destination/scripts/xplanet.sh" install "${package[@]}" "$@"
