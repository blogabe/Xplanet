# Wayland foreground wallpaper

Xplanet renders on Linux independently of the desktop. The opt-in
`desktop-wayland` session command manages a single display without
installing a login service. Plasma was qualified previously; GNOME,
Omarchy, plain Hyprland, Sway, and Niri are candidates pending the native
qualification listed below. No X11 fallback or generic Wayland support
is implied.

## Start and stop

Run from the logged-in, non-root desktop session. Requires zsh and Python
3.11+, plus the dependency for the detected adapter. From the complete
portable archive:

```sh
root=/absolute/path/to/xplanet
"$root/bin/xp" desktop-wayland probe
"$root/bin/xp" desktop-wayland run \
  --cache "$HOME/.local/state/xplanet-wayland" \
  --renderer "$root/bin/xplanet2" \
  --scene "$root/config/xplanet.toml" --project-root "$root"
```

Choose a new canonical absolute cache path under an existing, user-owned
parent that other users cannot write. Use a separate cache for each
desktop and its recovery state; the launcher refuses an unrecognized
cache. Never manually select its frame files. The probe reads the live
session and reports the adapter and display, but does not change settings
or prove that the rendered frame is visible. An unidentified or ambiguous
desktop is refused.

From a Sway session started at a text console, set `XDG_CURRENT_DESKTOP=sway`
and `XDG_SESSION_TYPE=wayland` if the display manager has not set them;
Xplanet still verifies the actual live Wayland and compositor IPC sockets.

The refresh interval is 300 seconds after each attempt; the explicit
`--interval SECONDS` option changes it. Match scene dimensions to the
display, and account for the desktop's native scaling. The renderer must
produce a complete bounded 8-bit RGB/RGBA PNG (64 MiB encoded, 24 million
pixels). Identical PNG bytes need no new wallpaper selection. A failed
first render leaves the desktop untouched; later render failures retain
the last good frame. The startup line records the launcher commit and
reported renderer version/commit. The supplied TOML, not Configurator
Apply, selects the scene. Schedule TotalMarker source feeds separately.
The rendering path supports the meteor and Santa overlays.

Ctrl-C or SIGTERM releases the wallpaper. If interrupted, preserve the
cache and use:

```sh
"$root/bin/xp" desktop-wayland restore --cache "$HOME/.local/state/xplanet-wayland"
```

The previous `desktop-plasma` command is replaced by this command;
an existing Plasma cache and its original recovery receipt are still
understood. No login job is installed. Back up personal scene and map
files before uninstalling. Do not remove recovery files while a desktop
may still display one of their frames.

## Plasma

Requires Qt 6 qdbus (for example `qdbus-qt6` on Debian), the active
Plasma Wayland shell, one display, and the static picture plugin.
Xplanet checks the current activity and desktop, the stored image and
live image, and the existing original file (or theme default). It
alternates two bounded frame slots and preserves the user's fit settings.
If the selection changes outside Xplanet, it refuses to overwrite the
new wallpaper. If recovery cannot be confirmed, choose the wallpaper in
Plasma Settings and keep the cache until no desktop references it.

Earlier Debian 13.8 trials on ARM64 and x64 confirmed visible refresh,
failed-render retention, and restoration; the refactored adapter must
repeat this qualification. See the [release verification record](../../docs/release-verification.md).

## GNOME

Requires the GNOME Wayland session and the system Python Gio bindings
(`python3-gi` on Ubuntu/Debian or `python3-gobject` on Fedora).
The launcher uses `/usr/bin/python3` for its GNOME helper even when the
foreground Python is installed elsewhere. Both light and dark URI keys
must be writable, and the picture must be enabled. One stable image
file is atomically replaced on each refresh; the URIs are written once.
This avoids accumulating cached paths in GNOME Shell 51. Existing
picture-options, colors, and style are not modified; native layout
and cropping may differ from macOS.

The receipt saves whether each key was explicitly set, including an
explicit value equal to its default. Recovery resets originally unset
keys and restores explicitly chosen values only if Xplanet still owns
the corresponding key. Changing either wallpaper externally stops
the refresh without overwriting the user's choice. If restoration is
unconfirmed, keep the same cache and retry after unlocking the settings.
Restoring GNOME's user-wide settings does not require the original display
layout; a connected second display cannot prevent recovery.

## Hyprland and Omarchy

Omarchy 4 uses its native shell and background link, not hyprpaper.
The launcher verifies the Hyprland instance/socket, the single
non-mirrored display, and the native selection. It refuses to fall
back when Omarchy is identified but not ready. It calls the native
background selection operation under Omarchy's own theme lock,
rather than writing the link itself. This affects the next login and
the lock screen. Its native crop is preserved; omit `--restore-fit`
there. Each changed frame has an immutable content-addressed path.
A bounded settled check and durable attempted-request receipt preserve
any frame still needed by a transition.

If a queued Omarchy selection cannot be confirmed, keep the receipt
and frame; wait for it to settle and retry explicit `restore`. If it
never lands, log out and back in, then run restore. The original
compositor instance must be verified gone before its pending request
can be abandoned. Native theme changes are left alone; Xplanet removes
only its verified unreferenced frame paths. Never force a restore over
another wallpaper or display.

Plain Hyprland currently uses the already-running hyprpaper daemon
with the modern `wallpaper` and `listactive` IPC. The caller must know
the original fit: `--restore-fit cover` (default), `contain`, or
`tile`. The current hyprpaper IPC cannot restore configured fill
or slideshow rules; those return at the next daemon start from the
user's configuration. Paths containing commas are refused. No
daemon is started or stopped. The saved receipt preserves the chosen
fit. This adapter stays until native tests justify replacing it with
the overlay below.

## Sway and Niri

Requires `swaybg` and the compositor's working local IPC (swaymsg or
niri). Xplanet owns only its own layer-shell surfaces, not your wallpaper
settings. It uses fit (the complete image with possible bars), reuses
two bounded frame files, starts a new swaybg before stopping the old
one, and ties both child lifetimes to the foreground process. A reported
image-load failure rejects the new process and keeps the previous frame. Process
liveness is **not** a presentation acknowledgment; the protocol does
not specify ordering within one layer. Native visual tests establish
compatibility only for the tested combinations.

Stop Xplanet first to change your wallpaper. If you change it while
Xplanet is running, the next refresh may cover your new choice; stopping
Xplanet exposes that choice. Xplanet never stops or edits the wallpaper
program that belongs to the desktop. An abrupt parent exit releases
the owned surfaces; explicit restore cleans only its private frame cache.
An unqualified desktop, including Labwc, Wayfire, or COSMIC, is refused.

## Qualification before 2.2.5 release

The current draft does **not** establish native qualification. Record
exact renderer, compositor, desktop shell, wallpaper tool, display
geometry and scale, package identity, and OS. On each row verify two
distinct five-minute visible refreshes with generated markers,
Ctrl-C and SIGTERM, kill -9 and explicit recovery where needed,
logout/login and lock/unlock, first and later render failures, manual
wallpaper changes, mismatched-aspect edge markers, scaled/rotated output
and hotplug/correct refusal, competing launchers, and a memory plateau
after repeated rapid refreshes.

| Native row | Additional checks |
| --- | --- |
| KDE Plasma, earlier Debian baseline | Full restoration and old recovery receipt; same activity/screen and fit. |
| GNOME 50 and 51 | Real repaint after each atomic rename, both light/dark settings and switch, explicit default versus unset, lock screen and memory plateau. |
| Omarchy ARM64 and stable x64 | Shell/link agreement, native transition under theme lock, shell restart, theme switch and switch back, dropped/late request and logout recovery. |
| Plain Hyprland | Test swaybg over an existing hyprpaper process before changing the adapter; if it fails, independently qualify hyprpaper for its documented fit and restoration limits. |
| Sway and Niri | Actual visual ordering, repeated handovers under load, existing wallpaper intact, config reload, compositor restart, failed replacement (including a live process reporting image-load failure), no owned swaybg after parent death, idle screen-off/wake, Niri overview. |

Only the tested desktop/version combinations may be advertised as
supported. Repeat two visible refreshes and normal/abrupt stop recovery
with the exact frozen Linux packages. The native tests are distinct from
CI's isolated settings, fake command, process lifetime, PNG, transaction,
and routing tests. No renderer change is needed.

Upstream interfaces:
[Plasma scripting](https://develop.kde.org/docs/plasma/scripting/api/),
[Gio Settings](https://docs.gtk.org/gio/class.Settings.html),
[Omarchy background selection](https://github.com/omacom/omarchy/blob/v4.6.3/bin/omarchy-theme-bg-set),
[hyprpaper IPC](https://wiki.hypr.land/0.56.0/hypr-ecosystem/hyprpaper/),
[swaybg](https://github.com/swaywm/swaybg), and
[layer-shell ordering](https://github.com/swaywm/wlr-protocols/blob/master/unstable/wlr-layer-shell-unstable-v1.xml).
