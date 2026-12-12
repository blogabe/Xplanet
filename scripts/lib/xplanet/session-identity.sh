#!/bin/sh
# Best-effort provenance for a desktop session, not a startup dependency.
# Never derive a commit from a version, a release tag, or a formula name.
[ "$#" -eq 3 ] || exit 2
root=$1 renderer=$2 report=$3
unknown=unknown

hash_value() {
    case "$1" in ''|*[!a-f0-9]*) return 1 ;; esac
    [ "${#1}" -eq 40 ]
}

size_bounded() {
    [ -f "$1" ] && [ ! -L "$1" ] || return 1
    bytes=$(/usr/bin/stat -f %z "$1" 2>/dev/null) ||
        bytes=$(/usr/bin/stat -c %s "$1" 2>/dev/null) || return 1
    case "$bytes" in ''|*[!0-9]*) return 1 ;; esac
    [ "$bytes" -le "$2" ]
}

pin() {
    LC_ALL=C /usr/bin/awk -F= -v key="$1" '
        $1 == key { value=$2; if (NF != 2 || ++count != 1) exit 1 }
        END { if (count != 1) exit 1; print value }
    ' "$pins"
}

matches_package_bytes() {
    size_bounded "$root/$1" 536870912 || return 1
    expected=$(LC_ALL=C /usr/bin/awk -v file="$1" '
        substr($0,65,2) == "  " && substr($0,67) == file {
            if (++count != 1) exit 1
            expected=substr($0,1,64)
        }
        END {
            if (count != 1 || expected !~ /^[0-9a-f]+$/) exit 1
            print expected
        }
    ' "$manifest") || return 1
    if [ -x /usr/bin/sha256sum ]; then
        actual=$(/usr/bin/sha256sum < "$root/$1") || return 1
    elif [ -x /usr/bin/shasum ]; then
        actual=$(/usr/bin/shasum -a 256 < "$root/$1") || return 1
    else
        return 1
    fi
    [ "${actual%% *}" = "$expected" ]
}

# Parse a single exact version from the already successful -version probe.
# Only this token, never the renderer's raw output or a private path, is logged.
version=$(printf '%s\n' "$report" | LC_ALL=C /usr/bin/awk '
    NR == 1 && $1 == "Xplanet" && $2 ~ /^[0-9]+[.][0-9]+([.][0-9]+)+$/ && length($2) <= 24 {
        print $2
    }
')
[ -n "$version" ] || version=$unknown

launcher=$unknown
renderer_commit=$unknown
git_bin=$(command -v git 2>/dev/null) || git_bin=
if [ "$git_bin" = /usr/bin/git ] && [ -x /usr/bin/xcode-select ] &&
   ! /usr/bin/xcode-select -p >/dev/null 2>&1; then
    # Avoid invoking the Apple development tools installer from launchd.
    git_bin=
fi
if [ -n "$git_bin" ] && [ -e "$root/.git" ]; then
    # Don't inherit GIT_DIR / GIT_WORK_TREE from a caller or use an ancestor repo.
    top=$(/usr/bin/env -i PATH="$PATH" "$git_bin" -C "$root" rev-parse --show-toplevel 2>/dev/null)
    if [ "$top" = "$root" ]; then
        value=$(/usr/bin/env -i PATH="$PATH" "$git_bin" -C "$root" rev-parse --verify HEAD 2>/dev/null)
        if hash_value "$value"; then launcher=$value; fi
    fi
fi

# A portable release has PACKAGE-PINS and member hashes. Read only the recorded
# ship locations; files elsewhere (e.g. a Homebrew keg) need their own proof.
manifest="$root/SHA256SUMS"
pins=
for candidate in "$root/PACKAGE-PINS" "$root/share/doc/xplanet2/PACKAGE-PINS"; do
    if [ -e "$candidate" ] || [ -L "$candidate" ]; then
        if [ -n "$pins" ]; then pins=; break; fi
        pins=$candidate
    fi
done
if [ -n "$pins" ] && size_bounded "$manifest" 524288 && size_bounded "$pins" 4096 &&
   [ "$(CDPATH= cd -- "${pins%/*}" && pwd -P)" = "${pins%/*}" ] &&
   matches_package_bytes "${pins#"$root/"}"; then
    if [ "$launcher" = "$unknown" ] && matches_package_bytes scripts/xplanet.sh &&
       value=$(pin launcher) && hash_value "$value"; then
        launcher=$value
    fi
    if [ "$renderer" = "$root/bin/xplanet2" ] &&
       [ "$(CDPATH= cd -- "$root/bin" && pwd -P)" = "$root/bin" ] &&
       [ "$version" != "$unknown" ] && [ "$(pin identity)" = "$version" ] &&
       matches_package_bytes bin/xplanet2; then
        value=$(pin renderer_release_commit) || value=$(pin renderer)
        if hash_value "$value"; then renderer_commit=$value; fi
    fi
fi

printf 'Xplanet desktop session: launcher_commit=%s renderer_version=%s renderer_commit=%s\n' \
    "$launcher" "$version" "$renderer_commit"
