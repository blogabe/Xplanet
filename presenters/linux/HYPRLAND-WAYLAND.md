# Hyprland Wayland wallpaper trial

This opt-in foreground route is a candidate for release qualification, not
an automatic wallpaper service. It runs only in the signed-in non-root
Hyprland Wayland session, with Python 3.11+, zsh, and one non-mirrored display.
It does not start, kill, or replace a wallpaper daemon or add a login job.
Omarchy 3 (swaybg), X11, other wallpaper programs, and distinct images on
multiple displays are not supported. On Omarchy, install zsh if missing:

```sh
sudo pacman -S zsh
```

## Select the wallpaper owner

Omarchy 4 uses its own native shell, not hyprpaper. The launcher detects
`OMARCHY_PATH` or the native shell; if that shell cannot answer, it refuses
instead of falling back to hyprpaper. Its background selection also affects
the lock screen and next login. Ordinary Hyprland with current hyprpaper
requires an already-running daemon. An older daemon that does not support
`listactive` and the current `wallpaper` command is refused. No wallpaper
service or configuration file is installed or modified directly.

Read-only check from a complete extracted archive in the desktop session:

```sh
./bin/xp desktop-hyprland probe
```

Optionally specify `--backend omarchy` or `--backend hyprpaper`; the latter
is refused in Omarchy. A probe checks the compositor identity, single
display, and restorable static image, without changing any settings. It is
not evidence of a visibly drawn frame.

## Foreground trial

Use a new private cache under an existing, user-owned, non-shared parent.
Use absolute canonical paths for the extracted archive and the cache:

```sh
root=/absolute/path/to/xplanet
"$root/bin/xp" desktop-hyprland run \
  --cache "$HOME/.local/state/xplanet-hyprland" \
  --renderer "$root/bin/xplanet2" \
  --scene "$root/config/xplanet.toml" --project-root "$root"
```

For plain Hyprland, add `--restore-fit contain` or `--restore-fit tile` if
that is your original hyprpaper fit. The default is `cover`; hyprpaper does
not report the actual fit or slideshow. Version 0.8.5 cannot restore `fill`
through IPC: a configured `fill` fit or slideshow only returns when
hyprpaper next starts from your own configuration. Do not select `fill` as
a restore fit. Neither the original image path nor the cache path may
contain a comma with hyprpaper. Omarchy controls its own fit and crops to
fill; omit `--restore-fit` there. Match the scene's width and height to the
probe's real display pixels to avoid scaling or cropping. Native fit and
label scaling are not equivalent to the macOS presenter.

The interval defaults to 300 seconds after each attempt. The renderer writes
a bounded complete PNG (8-bit RGB/RGBA, non-interlaced, 64 MiB encoded,
24 million pixels). Each changed image has an immutable content-addressed
file; identical PNG bytes do not cause another wallpaper update. The fixed
renderer emits deterministic PNGs for repeat renders; a different encoding
of identical pixels may harmlessly refresh the wallpaper. Keep the
previous frame through the native transition and remove older unreferenced
frames on later refreshes. Configurator Apply does not retarget this loop.
Use separate TotalMarker feed scheduling, as for Plasma; the existing render
function supplies the Santa and meteor overlays.

The first failed render leaves wallpaper unchanged; later failures retain the
last good frame. Ctrl-C or SIGTERM requests restoration of the original
static image. If the wallpaper is manually changed or the theme switches,
Xplanet leaves the new selection alone, retires the receipt and old managed
frames when safe, and the same cache can be used again. Omarchy remembers
per-theme backgrounds: removing the retired Xplanet file means its own theme
selection falls back rather than recalling a frozen Earth. Xplanet does not
write those theme records. Do not manually choose Xplanet's cache frames.

## Recovery

On an interrupted run, keep the same cache and use the exact same backend
from the same compositor session, or explicitly recover after logging into
the same one-display configuration. The saved receipt carries the original
fit; `--restore-fit` need not be repeated, and a conflicting one is refused.

```sh
"$root/bin/xp" desktop-hyprland restore \
  --cache "$HOME/.local/state/xplanet-hyprland"
```

A native acknowledgement alone is not enough. Omarchy must report the same
settled selection as its persistent background link; hyprpaper must report
the requested image on the same display. If a queued Omarchy request cannot
be confirmed within the bounded wait, do not issue a competing restore or
delete its frame. Wait for the pending selection to settle and retry explicit
restore. If it never becomes the selected image, log out and back in, then
run `restore` again. The launcher verifies that the original compositor
instance has exited; a second concurrently running compositor is not enough.
After logout the abandoned queue no longer blocks recovery. An unmanaged
wallpaper is left alone and an owned image is restored only on the matching
display. A changed display also refuses recovery until
the matching display is back. Never force a restore over someone else's
selection. Successful restoration or a verified external change removes
unreferenced frames only after the native transition; old theme references
fall back naturally. Retain the cache while the desktop might still refer
to it. A new compositor session with the same display can recover only an
owned frame; an unrelated picture is never overwritten.

## Qualification gate

Offline mocks do not qualify desktop support. In new disposable guests,
record installed Omarchy, Hyprland, hyprpaper and renderer versions, exact
socket/instance, output pixels and fit. Verify these separately:

- Both backends: two distinct visible five-minute refreshes with generated
  markers; Ctrl-C and SIGTERM restore; kill -9 followed by explicit restore;
  first/later render failures; manual selection left alone; logout/login
  and recovery; mismatched-aspect fixture with identifiable edge markers.
- Omarchy: native shell ready, linked and selected paths agree; lock/unlock,
  native shell restart, theme switch and switch back (no frozen Earth), a
  pending native transition during stop and a new manual background after
  timeout; actual settled visible transitions and no late Xplanet reapply.
- Plain hyprpaper: cover, contain, tile on restore; daemon restart returns
  its own configured wallpaper and stops Xplanet; document fill/slideshow
  limits after testing. Generic hyprpaper must pass independently of Omarchy.
- Repeat two distinct refreshes, normal/abrupt stop recovery, and a real
  marker scene with the exact frozen Linux packages. Qualify Omarchy on ARM64 and stable x64, and standalone Hyprland on at
  least one architecture; no renderer change or pre-qualification claim.

The supported native Omarchy shell method is the selection operation used
by the upstream script. The adapter holds Omarchy's own theme lock and
calls that operation instead of the wrapper's direct-symlink fallback, so a
shell failure cannot silently bypass verification. Native IPC is not an
atomic compare-and-set on standalone hyprpaper; ownership is rechecked
immediately before and after the write.

Upstream interfaces: [Omarchy native background selection](https://github.com/omacom/omarchy/blob/v4.6.3/bin/omarchy-theme-bg-set),
[Omarchy background service](https://github.com/omacom/omarchy/blob/v4.6.3/shell/services/BackgroundSwitch.qml),
[hyprpaper IPC](https://wiki.hypr.land/0.56.0/hypr-ecosystem/hyprpaper/).
