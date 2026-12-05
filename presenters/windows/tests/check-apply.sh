#!/bin/sh
# Host-side synthetic tests only. Never runs a Windows binary.
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
scratch=$(mktemp -d "${TMPDIR:-/tmp}/xplanet-win-apply-tests.XXXXXXXX")
trap 'rm -rf -- "$scratch"' EXIT
trap 'exit 1' HUP INT TERM
"${CXX:-c++}" -std=c++17 -Wall -Wextra -Werror -O2 "$here/test_wallpaper_apply.cpp" -o "$scratch/check"
"$scratch/check" "$@"
