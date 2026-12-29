# Hyprland Wayland wallpaper trial

This opt-in foreground route is a candidate for release qualification, not
an automatic wallpaper service. It runs only in the signed-in non-root
Hyprland Wayland session, with Python 3.11+, zsh, and one non-mirrored display.
It does not start, kill, or replace a wallpaper daemon or add a login job.

## Select the wallpaper owner

Omarchy 4.6.3 uses its own native shell, not hyprpaper. Use `--backend omarchy`.
The shell controls cropping and transitions, and its selected background may
also be used on the lock screen. Do not start hyprpaper to replace it.
Ordinary Hyprland with current hyprpaper uses `--backend hyprpaper`; it requires
an already-running daemon with a static image on the only display and a
user-confirmed `--original-fit` (`cover`, `contain`, `tile`, or `fill`).
The native Omarchy and standalone hyprpaper paths need separate guest tests.

Read-only checks, using the extracted archive from the desktop session:

```sh
./bin/xp desktop-hyprland probe --backend omarchy
```

Substitute `hyprpaper` for the other owner. A successful probe checks the
compositor identity, single display, and restorable static image; it does
not change the wallpaper or certify that a frame has been visibly displayed.

## Foreground trial

Use a new private cache under an existing, user-owned, non-shared parent.
Use absolute canonical paths for the extracted archive and the cache:

```sh
root=/absolute/path/to/xplanet
"$root/bin/xp" desktop-hyprland run --backend omarchy \
  --cache "$HOME/.local/state/xplanet-hyprland" \
  --renderer "$root/bin/xplanet2" \
  --scene "$root/config/xplanet.toml" --project-root "$root"
```

For hyprpaper replace `--backend omarchy` with `--backend hyprpaper` and
add `--original-fit` with the actual current fit. The fit is not returned
by hyprpaper; do not guess. The interval defaults to 300 seconds after each
attempt. The renderer writes a bounded complete PNG (8-bit RGB/RGBA,
non-interlaced, 64 MiB encoded, 24 million pixels). The supplied scene
controls the dimensions. Configurator Apply does not retarget this loop.
Use separate TotalMarker refresh scheduling, as for Plasma.

The first failed render leaves the wallpaper unchanged; subsequent failed
renders retain the last good frame. Ctrl-C or SIGTERM requests restoration
of the original static image. If the wallpaper or display changes outside
Xplanet, the loop stops instead of overwriting it. Do not run two sessions
against the same display, even with separate caches. Native fit and scene
aspect ratio determine whether edges are cropped; no macOS contain/label
scaling parity is claimed.

On an interrupted run, keep the same cache and use the exact same backend
and fit from the same compositor session, after any theme transition settles:

```sh
"$root/bin/xp" desktop-hyprland restore --backend omarchy \
  --cache "$HOME/.local/state/xplanet-hyprland"
```

An ambiguous native transition may refuse restoration; wait for the shell
and selection to settle, and use your usual desktop settings to choose the
original image if ownership no longer matches. Never force a restore over
another wallpaper selection. Keep the receipt and frame files until the
shell no longer refers to them, including any queued transition. A new
compositor instance or changed display requires a new cache after resolving
any previous selection. Remove obsolete caches only after confirming they
are unreferenced. No services, config files, or theme files are installed.

## Qualification gate

Offline mocks do not qualify desktop support. In new disposable guests:
record installed versions and Wayland instance; confirm readiness, original
image and fit, visible apply, two five-minute refreshes with live marker
changes, last-good retention on a render failure, SIGTERM and explicit
recovery, refusal after manual changes, interrupted/queued native theme
transition, monitor mode change, and an aspect-mismatch fixture with visible
edge markers. Verify the actual packaged renderer, both supported version
pairings, and original restoration. Keep generic hyprpaper unqualified until
its own native witness passes.

Upstream interfaces: [Omarchy native background selection](https://github.com/omacom/omarchy/blob/v4.6.3/bin/omarchy-theme-bg-set),
[Omarchy background service](https://github.com/omacom/omarchy/blob/v4.6.3/shell/services/BackgroundSwitch.qml),
[hyprpaper IPC](https://wiki.hypr.land/0.56.0/hypr-ecosystem/hyprpaper/).
