# Wayland foreground wallpaper

Xplanet renders on Linux independently of the desktop. The opt-in
`desktop-wayland` command manages wallpaper on one display without
installing a login service. See [platform support](../../docs/platform-support.md)
for tested desktops and versions. No X11 fallback is provided.

## Start and stop

Run from the logged-in, non-root desktop session. Requires zsh, Python
3.11+, and the desktop-specific dependencies below. From the complete
portable archive:

```sh
root=/absolute/path/to/xplanet
"$root/bin/xp" desktop-wayland probe
"$root/bin/xp" desktop-wayland run \
  --cache "$HOME/.local/state/xplanet-wayland" \
  --renderer "$root/bin/xplanet2" \
  --scene "$root/config/xplanet.toml" --project-root "$root"
```

Choose a new absolute cache path under an existing, private, user-owned
parent. Use a separate cache for each desktop; never manually select its
frame files. The read-only probe checks the session and display, not
whether a frame is visible. Unknown or ambiguous desktops are refused.
For Sway started from a console, set `XDG_CURRENT_DESKTOP=sway` and
`XDG_SESSION_TYPE=wayland` if they are missing.

The default interval is 300 seconds; use `--interval SECONDS` to change it.
Match scene dimensions to the display and its scaling. Frames must be
8-bit RGB/RGBA PNGs, at most 64 MiB and 24 million pixels. A failed
first render leaves the wallpaper unchanged; later failures keep the
last good frame. The supplied TOML, not Configurator Apply, selects the
scene. Meteor and Santa overlays work here; schedule TotalMarker source
feeds separately.

Ctrl-C or SIGTERM releases the wallpaper. After interruption, preserve
the cache and run:

```sh
"$root/bin/xp" desktop-wayland restore --cache "$HOME/.local/state/xplanet-wayland"
```

This replaces `desktop-plasma`, including recovery of its existing
caches. Do not remove recovery files while the desktop may reference
them.

## Plasma

Requires Qt 6 qdbus (for example `qdbus-qt6` on Debian), Plasma Wayland,
and the static picture plugin. Xplanet preserves the user's fit settings.
If restoration refuses, choose your wallpaper in Plasma Settings.
If you chose a new wallpaper while Xplanet ran, keep that choice and
use a **new cache path** for the next run. Retain the old cache until
you confirm that the desktop no longer references its frames.

## GNOME

Requires GNOME Wayland and Gio bindings for `/usr/bin/python3`
(`python3-gi` on Ubuntu/Debian or `python3-gobject` on Fedora).
Both light and dark wallpaper settings must be writable and the picture
enabled. Native layout and cropping may differ from macOS; existing
style and colors are preserved. Changing either wallpaper outside
Xplanet stops refresh without overwriting your choice. If restoration
refuses, keep the same cache and retry after unlocking the settings.
Restoration does not require the original display layout.

## Hyprland and Omarchy

Omarchy 4 requires its native shell; Xplanet refuses if it isn't ready.
Native cropping, the lock screen, and the next login may be affected.
Omit `--restore-fit`. If a wallpaper switch cannot be confirmed, retain
the cache, wait for the switch to settle, and retry restore. If it never
lands, log out and back in, then run restore. Never force a restore over
another wallpaper or display.

Plain Hyprland requires already-running hyprpaper with modern
`wallpaper` and `listactive` IPC. Supply the original fit with
`--restore-fit cover` (default), `contain`, or `tile`. Fill and slideshow
rules return when hyprpaper restarts from its configuration. Paths with
commas are refused. Xplanet does not start or stop the daemon.

## Sway and Niri

Requires `swaybg` and working `swaymsg` or `niri` IPC. Xplanet displays
the full image, with possible bars, without changing your wallpaper
settings. Stop Xplanet before changing your wallpaper; otherwise the next
refresh may cover your new choice. Stopping exposes that choice.
After an abrupt exit, run restore to clean the private frame cache.
Xplanet never stops or edits the desktop's own wallpaper program.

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
