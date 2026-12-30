#!/bin/sh
# Never connects to a live session or updates real settings.
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
scratch=$(mktemp -d "${TMPDIR:-/tmp}/xplanet-gnome-schema.XXXXXXXX")
trap 'rm -rf -- "$scratch"' EXIT
trap 'exit 1' HUP INT TERM
umask 077
mkdir "$scratch/schema" "$scratch/settings"
cat > "$scratch/schema/mock.gschema.xml" <<'XML'
<schemalist>
  <schema id="org.gnome.desktop.background" path="/org/gnome/desktop/background/">
    <key name="picture-uri" type="s"><default>'file:///mock-light.png'</default></key>
    <key name="picture-options" type="s"><default>'zoom'</default></key>
    <key name="picture-uri-dark" type="s"><default>'file:///mock-dark.png'</default></key>
  </schema>
</schemalist>
XML
glib-compile-schemas --strict "$scratch/schema"
export GSETTINGS_SCHEMA_DIR="$scratch/schema" GSETTINGS_BACKEND=keyfile
export XDG_CONFIG_HOME="$scratch/settings" XP_TEST_ONLY=1 PYTHONDONTWRITEBYTECODE=1
unset DBUS_SESSION_BUS_ADDRESS
"${PYTHON_GNOME:-/usr/bin/python3}" "$here/test_gnome_wallpaper.py"

# Optional real Linux renderer exercise at desktop resolution. The schema is
# still isolated and the executable is used only in its headless path.
if [ "$#" -gt 0 ]; then
    case "$1" in /*) renderer=$1 ;; *) echo 'use an absolute renderer path' >&2; exit 2;; esac
    mkdir "$scratch/fixtures" "$scratch/fixtures/images"
    "${PYTHON_GNOME:-/usr/bin/python3}" - "$here" "$scratch/fixtures" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from test_gnome_wallpaper import frame
assets = Path(sys.argv[2])
(assets / "images" / "day.png").write_bytes(frame(25))
(assets / "images" / "night.png").write_bytes(frame(2))
(assets / "scene.conf").write_text("[earth]\nmap=day.png\nnight_map=night.png\n")
PY
    cd "$scratch/fixtures"
    "$renderer" --frame-pipe 5120x2160 -config "$PWD/scene.conf" -searchdir "$PWD" \
        -target earth -date 20261125.120000 -starfreq 0 -latitude 15 -longitude 30 > frame.png
    digest=$("$here/../gnome_wallpaper.py" --check-frame frame.png)
    [ "$digest" = "$(sha256sum frame.png | cut -d " " -f 1)" ]
    printf 'PASS: real Linux Rust 5120x2160 frame digest %s\n' "$digest"
fi
