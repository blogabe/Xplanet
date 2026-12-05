#!/bin/sh
set -eu
case "${1:-}" in /*) out=$1 ;; *) echo 'Usage: presenters/macos/build.sh /absolute/output/directory' >&2; exit 2;; esac
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
[ "$(uname -s)" = Darwin ] || { echo 'macOS Swift toolchain required' >&2; exit 2; }
target=${XP_SWIFT_TARGET:-$(uname -m)-apple-macos13.0}
mkdir -p "$out"
xcrun swiftc -swift-version 6 -warnings-as-errors -target "$target" \
    -module-cache-path "$out/swift-module-cache" -O \
    -o "$out/xplanet-desktop" "$here/DisplayPlan.swift" "$here/FrameTransport.swift" "$here/WarmFrameTransport.swift" "$here/RefreshPolicy.swift" "$here/main.swift"
