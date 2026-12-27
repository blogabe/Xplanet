#!/bin/sh
# Run pure planning tests and the real helper's headless renderer path.
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
case "${1:-}" in ""|/*) renderer=${1:-} ;; *) echo 'Give an absolute renderer path' >&2; exit 2;; esac
# Production passes the canonical selected executable to the presenter.
if [ -n "$renderer" ]; then
    renderer=$(python3 -c 'from pathlib import Path; import sys; print(Path(sys.argv[1]).resolve(strict=True))' "$renderer")
fi
scratch=$(mktemp -d "${TMPDIR:-/tmp}/xplanet-macos-check.XXXXXXXX")
trap 'rm -rf -- "$scratch"' EXIT
trap 'exit 1' HUP INT TERM
mkdir "$scratch/home" "$scratch/scene" "$scratch/scene/images"
export HOME="$scratch/home" LC_ALL=C
"$here/../build.sh" "$scratch"
xcrun swiftc -swift-version 6 -warnings-as-errors -module-cache-path "$scratch/swift-module-cache" \
    -O -o "$scratch/planner" "$here/../DisplayPlan.swift" "$here/DisplayPlanChecks.swift"
"$scratch/planner"
xcrun swiftc -swift-version 6 -warnings-as-errors -module-cache-path "$scratch/swift-module-cache" \
    -o "$scratch/refresh-policy" "$here/../DisplayPlan.swift" "$here/../RefreshPolicy.swift" "$here/RefreshPolicyChecks.swift"
mkdir "$scratch/refresh-fixture"
"$scratch/refresh-policy" "$scratch/refresh-fixture"
helper="$scratch/xplanet-desktop"
"$helper" --help | grep -q '^Usage: xplanet-desktop'
capabilities=$("$helper" --capabilities)
printf '%s\n' "$capabilities" | grep -qx 'Warm frame transport: 1'
printf '%s\n' "$capabilities" | grep -qx 'Desktop placement: 1'
printf '%s\n' "$capabilities" | grep -qx 'Desktop centered fit: 1'
printf '%s\n' "$capabilities" | grep -qx 'Desktop native preflight: 1'
printf '%s\n' 'PASS: headless helper advertises exact warm transport capability'
cd "$scratch/scene"

# The headless fitted path must pass the correct source raster and logical
# typography scale to a renderer, and return the full padded display frame.
python3 - "$scratch/fit-source.png" <<'PYFIT'
import struct, sys, zlib
def chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
with open(sys.argv[1], "wb") as stream:
    stream.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 64, 32, 8, 2, 0, 0, 0))
                 + chunk(b"IDAT", zlib.compress((b"\0" + b"\xff\x11\x22" * 64) * 32))
                 + chunk(b"IEND", b""))
PYFIT
cat > "$scratch/fit-renderer" <<'SHFIT'
#!/bin/sh
set -eu
[ "$*" = "--frame-pipe 64x32 --scene scene.toml --display-label-scale 2000" ]
cat "${0%/*}/fit-source.png"
SHFIT
chmod 700 "$scratch/fit-renderer"
fit=$(XPLANET_V2_CENTER_FIT=2x1 "$helper" --check-centered-fit 64x40 32x20 "$scratch/fit-result.png" \
    "$scratch/fit-renderer" "$PWD" 1 5 1 -- --scene scene.toml)
[ "$fit" = '64x32+0+4 labels 2000' ]
/usr/bin/sips -g pixelWidth -g pixelHeight "$scratch/fit-result.png" > "$scratch/fit-size"
grep -q 'pixelWidth: 64$' "$scratch/fit-size"
grep -q 'pixelHeight: 40$' "$scratch/fit-size"
printf '%s\n' 'PASS: centered frame and logical label scale passed through the headless presenter'

# The receipt contract is a single pathname. A replacement while the
# renderer is working must discard even a well-formed image.
mkdir -p "$scratch/scene/config"
printf '{"schema":3}\n' > "$scratch/scene/config/desktop-v2.scene"
printf 'fixture scene\n' > "$scratch/scene/config/reviewed.toml"
printf 'reviewed asset\n' > "$scratch/scene/images/reviewed-asset"
cat > "$scratch/review-renderer" <<'SHREVIEW'
#!/bin/sh
set -eu
root=$(CDPATH= cd -- "${0%/*}/scene" && pwd -P)
case "$1" in
    --toml-handoff-v1|--toml-handoff-v2)
        if [ "$1" = --toml-handoff-v1 ]; then
            grep -q '"schema":3' "$root/config/desktop-v2.scene" || exit 2
        else
            grep -q '"schema":4' "$root/config/desktop-v2.scene" || exit 2
        fi
        if [ "$1" = --toml-handoff-v2 ] && [ "${FIXTURE_ASSET_CHANGE:-0}" = 1 ]; then
            [ "$(cat "$root/images/reviewed-asset")" = 'reviewed asset' ] || exit 2
        fi
        printf '%s\n' "$root/config/reviewed.toml"
        ;;
    --frame-pipe)
        cat "${0%/*}/fit-source.png"
        if [ "${FIXTURE_REVIEW_CHANGE:-0}" = 1 ]; then
            printf 'edited during render\n' >> "$root/config/reviewed.toml"
        fi
        if [ "${FIXTURE_ASSET_CHANGE:-0}" = 1 ]; then
            printf 'asset edited during render\n' > "$root/images/reviewed-asset"
        fi
        ;;
    *) exit 2 ;;
esac
SHREVIEW
chmod 700 "$scratch/review-renderer"
export XPLANET_V2_REVIEW_ROOT=$(pwd -P)
"$helper" --check-frame 64x32 "$scratch/review-renderer" "$PWD" 1 5 1 -- --scene "$XPLANET_V2_REVIEW_ROOT/config/reviewed.toml" >/dev/null
if FIXTURE_REVIEW_CHANGE=1 "$helper" --check-frame 64x32 "$scratch/review-renderer" "$PWD" 1 5 1 -- --scene "$XPLANET_V2_REVIEW_ROOT/config/reviewed.toml" > "$scratch/review-out" 2> "$scratch/review-err"; then
    echo 'unexpected success for a reviewed scene edited during its render' >&2
    exit 1
fi
[ ! -s "$scratch/review-out" ]
grep -q 'reviewed desktop scene changed; review it again and restart' "$scratch/review-err"
# Legacy frames keep drawing when ordinary assets change; static v2 frames do not.
FIXTURE_ASSET_CHANGE=1 "$helper" --check-frame 64x32 "$scratch/review-renderer" "$PWD" 1 5 1 -- --scene "$XPLANET_V2_REVIEW_ROOT/config/reviewed.toml" >/dev/null
printf 'reviewed asset\n' > "$scratch/scene/images/reviewed-asset"
printf '{"schema":4}\n' > "$scratch/scene/config/desktop-v2.scene"
"$helper" --check-frame 64x32 "$scratch/review-renderer" "$PWD" 1 5 1 -- --scene "$XPLANET_V2_REVIEW_ROOT/config/reviewed.toml" >/dev/null
if FIXTURE_ASSET_CHANGE=1 "$helper" --check-frame 64x32 "$scratch/review-renderer" "$PWD" 1 5 1 -- --scene "$XPLANET_V2_REVIEW_ROOT/config/reviewed.toml" > "$scratch/review-out" 2> "$scratch/review-err"; then
    echo 'unexpected success when only a reviewed dependency changed during render' >&2
    exit 1
fi
[ ! -s "$scratch/review-out" ]
grep -q 'reviewed desktop selection did not verify; review it again and restart' "$scratch/review-err"
unset XPLANET_V2_REVIEW_ROOT
printf '%s\n' 'PASS: reviewed scenes remain bound through native frame publication'

if [ -n "$renderer" ]; then
    # Small asymmetric image with varied channels, no dependency on
    # system maps, Python imaging packages, or live user state.
    python3 - "$PWD" <<'PY'
from pathlib import Path
import struct, sys, zlib
scene = Path(sys.argv[1])
def chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
def write(name, phase):
    pixels = bytearray()
    for y in range(32):
        pixels.append(0)
        for x in range(64):
            pixels.extend(((x * 4 + phase) % 256, y * 8, (x * 8 + y * 3) % 256))
    ihdr = struct.pack(">IIBBBBB", 64, 32, 8, 2, 0, 0, 0)
    (scene / "images" / name).write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))
write("fixture-day.png", 0)
write("fixture-night.png", 31)
(scene / "fixture.toml").write_text("""schema_version = 1
[target]
body = "earth"
[camera]
projection = "orthographic"
latitude_deg = 15.0
longitude_deg = 30.0
[clock]
utc = "2026-11-25T12:00:00Z"
[maps]
day = "images/fixture-day.png"
night = "images/fixture-night.png"
[layers]
star_frequency = 0
[output]
width = 160
height = 80
""")
PY
    root=$(pwd -P)
    cp fixture.toml config/xplanet.toml
    "$renderer" --toml-handoff-v1 review "$root" fixture.toml > "$scratch/legacy-receipt"
    python3 -c 'import json,sys; assert json.load(open(sys.argv[1]))["schema"] in (2,3)' "$scratch/legacy-receipt"
    cp "$scratch/legacy-receipt" config/desktop-v2.scene
    set -- --scene "$root/fixture.toml" --project-root "$root"
    expected=$("$renderer" --frame-pipe 160x80 "$@" | /usr/bin/shasum -a 256 | cut -d ' ' -f 1)
    legacy_digest=$(XPLANET_V2_REVIEW_ROOT="$root" "$helper" --check-frame 160x80 "$renderer" "$root" 1 30 1 -- "$@")
    [ "$expected" = "$legacy_digest" ]
    cp images/fixture-day.png "$scratch/day-original.png"
    cp images/fixture-night.png images/fixture-day.png
    XPLANET_V2_REVIEW_ROOT="$root" "$helper" --check-frame 160x80 "$renderer" "$root" 1 30 1 -- "$@" >/dev/null
    cp "$scratch/day-original.png" images/fixture-day.png
    rm config/desktop-v2.scene config/xplanet.toml
    printf '%s\n' 'PASS: actual legacy receipt permits ordinary map changes, no native dependency certification'
    if "$renderer" --capabilities | python3 -c 'import json,sys; sys.exit(0 if "handoff.native_dependencies.v2" in json.load(sys.stdin).get("scene_features",[]) else 1)'; then
        root=$(pwd -P)
        cp fixture.toml config/xplanet.toml
        "$renderer" --toml-handoff-v2 review "$root" fixture.toml > "$scratch/native-receipt"
        python3 -c 'import json,sys; assert json.load(open(sys.argv[1]))["schema"] == 4' "$scratch/native-receipt"
        cp "$scratch/native-receipt" config/desktop-v2.scene
        set -- --scene "$root/fixture.toml" --project-root "$root"
        expected=$("$renderer" --frame-pipe 160x80 "$@" | /usr/bin/shasum -a 256 | cut -d ' ' -f 1)
        native_digest=$(XPLANET_V2_REVIEW_ROOT="$root" "$helper" --check-frame 160x80 "$renderer" "$root" 1 30 1 -- "$@")
        [ "$expected" = "$native_digest" ]
        cp images/fixture-day.png "$scratch/day-original.png"
        cp images/fixture-night.png images/fixture-day.png
        if XPLANET_V2_REVIEW_ROOT="$root" "$helper" --check-frame 160x80 "$renderer" "$root" 1 30 1 -- "$@" > "$scratch/native-review-out" 2> "$scratch/native-review-err"; then
            echo 'unexpected success with stale native schema-4 dependency' >&2
            exit 1
        fi
        [ ! -s "$scratch/native-review-out" ]
        cp "$scratch/day-original.png" images/fixture-day.png
        rm config/desktop-v2.scene config/xplanet.toml
        printf '%s\n' 'PASS: actual schema-4 native review binds map dependency and refuses stale frame'
    fi
    for canvas in 160x80 81x161 5120x2160; do
        set -- --scene "$PWD/fixture.toml" --project-root "$PWD"
        "$renderer" --frame-pipe "$canvas" "$@" > "$scratch/direct.png"
        sha=$(/usr/bin/shasum -a 256 "$scratch/direct.png" | cut -d " " -f 1)
        digest=$("$helper" --check-frame "$canvas" "$renderer" "$PWD" 1 30 1 -- "$@")
        [ "$sha" = "$digest" ]
        warm=$("$helper" --check-warm-frames "$canvas" "$renderer" "$PWD" 1 30 1 -- "$@")
        [ "$warm" = "$(printf '%s\n%s\n%s' "$sha" "$sha" "$sha")" ]
        printf 'PASS: %s cold and warm PNG digests match (%s)\n' "$canvas" "$sha"
    done
    printf F | "$renderer" --frame-worker-rgbx 81x161 "$@" > "$scratch/direct.rgbx"
    raw_sha=$(python3 - "$scratch/direct.rgbx" <<'PYRAW'
import hashlib, struct, sys
with open(sys.argv[1], 'rb') as stream:
    header = stream.read(16)
    assert struct.unpack(">4sB3xII", header) == (b"XPW1", 2, 81, 161)
    size, = struct.unpack(">I", stream.read(4))
    samples = stream.read()
    assert size == len(samples) == 81*161*4
    print(hashlib.sha256(samples).hexdigest())
PYRAW
)
    raw=$("$helper" --check-raw-frames 81x161 "$renderer" "$PWD" 1 30 1 -- "$@")
    [ "$raw" = "$(printf '%s\n%s\n%s' "$raw_sha" "$raw_sha" "$raw_sha")" ]
    printf '%s\n' 'PASS: raw RGBX payloads accepted without PNG encoding'
fi

failure() {
    reason=$1
    timeout=$2
    program=$3
    printf '#!/bin/sh\n%s\n' "$program" > "$scratch/worker"
    chmod 700 "$scratch/worker"
    if "$helper" --check-frame 160x80 "$scratch/worker" "$PWD" 1 "$timeout" 1 -- > "$scratch/out" 2> "$scratch/err"; then
        echo "unexpected success: $reason" >&2
        exit 1
    fi
    [ ! -s "$scratch/out" ]
    grep -Fq "$reason" "$scratch/err"
}
failure 'no fresh frame' 5 'exit 0'
failure 'incomplete or invalid PNG' 5 'printf not-a-png'
failure 'renderer terminated (4)' 5 'exit 4'
failure 'renderer timed out' 0.25 'exec /bin/sleep 10'
failure 'frame pipe exceeded byte limit' 10 'exec /bin/dd if=/dev/zero bs=1048576 count=65'
printf '%s\n' 'PASS: five malformed/failed frame transport cases'
