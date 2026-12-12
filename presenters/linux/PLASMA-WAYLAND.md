# Plasma Wayland wallpaper development

The low-level presenter’s direct command-line entry point is read-only:

```sh
python3 presenters/linux/plasma_wallpaper.py --probe
```

Run it as the signed-in user from Plasma Wayland. It needs Qt 6 qdbus
(`qdbus-qt6` on Debian) and rejects other session types, root, and more
than one attached screen. It reports whether the active containment
uses the static picture plugin and has an explicit source image. It
does not print the source path or activity identifier.

The initial native probe passed on Debian 13 ARM64, Plasma 6.3.6. The
stock guest has a static picture with no explicit image override.
Treat its empty image as a distinct state, not as an unreadable file
or an explicit path. The guest's native APIs accepted two picture
changes, refused a stale prior image and returned to the theme default
on restore. Plasma can retain an explicit empty Image key rather than
removing the key; the effective setting and fill mode matched before
and after. This is API evidence, not a visual or managed-loop pass.

## Before enabling writes or refresh

- Prove actual visible apply and restore for an explicit picture and
  the theme default. Keep plugin, layout and lock screen settings
  unchanged. Confirm the managed helper against the live wallpaper
  API as well as the stored setting.
- Give the refresh loop a private cache, bounded staged frames and
  a restore receipt. Check identity and prior wallpaper before each
  write; preserve the last good frame on render failure. Stop rather
  than take over after a manual wallpaper change or a changed target.
- Exercise startup, repeated refresh, failed render, clean stop, and
  recovery after an interrupted apply. Verify display sizing and label
  legibility. Initial scope is one attached Plasma Wayland desktop;
  GNOME, X11 and multi-display are not implied.
- Verify the Windows native helper separately. Its current safe refusal
  for unconfirmed Picture mode is not a qualification pass.
- Qualify the release with the actual packaged renderer. With 2.2.3 and
  later, verify a scene still renders before its generated marker and arc
  files exist.

References: [Plasma scripting API](https://develop.kde.org/docs/plasma/scripting/api/)
and [Plasma 6.3 D-Bus interface](https://github.com/KDE/plasma-workspace/blob/Plasma/6.3/shell/dbus/org.kde.PlasmaShell.xml).

## Opt-in foreground trial

The explicit Linux launcher entry point is still a candidate. It does
not install a service, change login behavior, or replace the macOS
`start`, `restart` and `stop` commands. Run in the
signed-in Plasma Wayland session, with a dedicated private cache under a
user-owned directory. Configurator Review and Apply do not retarget this
route. Use the saved scene file named by `--scene`; to switch scenes,
stop the foreground run and start it again with the new path:

```sh
./scripts/xplanet.sh desktop-plasma run \
  --cache "$HOME/.local/state/xplanet-plasma" \
  --renderer /absolute/path/to/xplanet2 \
  --scene /absolute/path/to/scene.toml \
  --project-root /absolute/path/to/scene-assets
```

The interval defaults to 300 seconds after the previous attempt.
Rendering is limited to 90 seconds and the accepted PNG profile is
8-bit RGB/RGBA, non-interlaced, at most 64 MiB encoded and 24 million
pixels. Passing the standalone renderer's 8K tests does not extend
this candidate's bounds. A failed initial frame leaves wallpaper
untouched; a later failed render leaves the last confirmed frame.
Only a previously confirmed slot is managed. Ctrl-C or SIGTERM
restores the original, unless the desktop changed outside Xplanet.
After an unclean exit, run `./scripts/xplanet.sh desktop-plasma restore --cache PATH`
from the same session before trying another run on that cache. Use the
exact cache passed to `run`. If restore refuses because wallpaper changed
outside Xplanet or ownership cannot be verified, do not force it. Select
your original image (or the theme default) in Plasma Settings, and keep
the cache until no wallpaper points to one of its frames. Back up your
TOMLs, custom maps, and other personal assets before removing the checkout.
See [Disable desktop automation](../../docs/management.md#disable-desktop-automation).
The foreground output records the launcher commit, reported renderer
version, and verified renderer commit once at startup.

The Debian guest ran the foreground loop with a fault-injection
renderer: two scheduled frames, a failed third render with the second
retained in the live API, and SIGTERM with the theme default restored.
The released Linux ARM64 2.1.0 renderer also produced two distinct
1280×800 Earth frames matching the guest’s active display mode. A
missing map kept frame two installed and SIGTERM restored the theme
default. Guest screenshots showed the Earth frame with the Plasma panel intact,
then the original Debian theme wallpaper after stop. Windows is not
covered by this result. The Debian image did not have zsh installed;
the native trial invoked the Python entry point directly.
