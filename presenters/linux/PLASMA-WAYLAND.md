# Plasma Wayland wallpaper development

This backend is not connected to the launcher. Its only command-line
entry point is read-only:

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
- Qualify the release with the actual packaged renderer, including the
  optional-marker schema, before repointing either Homebrew formula.

References: [Plasma scripting API](https://develop.kde.org/docs/plasma/scripting/api/)
and [Plasma 6.3 D-Bus interface](https://github.com/KDE/plasma-workspace/blob/Plasma/6.3/shell/dbus/org.kde.PlasmaShell.xml).
