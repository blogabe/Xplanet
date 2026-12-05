# GNOME Wayland wallpaper presenter candidate

An explicit, file-backed adapter for GNOME Shell on Wayland. This is not a
universal Wayland presenter and is not installed or started by the launcher.
No X11 fallback, desktop shell scripting, or direct edits to dconf files. It
takes one finished renderer PNG and uses the documented GNOME background
schema and Gio API. Both light and dark image URIs change in one delayed
GSettings transaction; position, rendering style, colors, and screen lock
settings are untouched. This schema does not select a per-monitor image.

Requires system Python 3.11+ with PyGObject and Gio, dconf, and a GNOME Wayland
user session whose background schema exposes both keys. For example,
`python3-gi` and `gir1.2-glib-2.0` are the relevant Debian bindings. The
headless PNG check uses only Python's standard library. Tooling belongs to
the Linux presenter, not launcher lifecycle or the Rust renderer.

## Contract

```sh
presenters/linux/gnome_wallpaper.py --check-frame /absolute/frame.png
```

The headless command prints the SHA-256 of a valid complete 8-bit RGB/RGBA
PNG, returning nonzero on bad input. It does not read or change desktop
settings. Accepts no more than 24 million pixels or 64 MiB encoded bytes.

The explicit `--apply /absolute/frame.png --cache /absolute/private/cache`
form **sets the desktop background** and must be used only with user opt-in
from the logged-in GNOME Wayland session. Use a local, dedicated state path
inside the user's private writable directory, typically under XDG state.
On first use the cache path must not exist; the presenter marks its own
new private directory and later refuses to adopt an unmarked directory.
Do not pick images inside the cache manually, point any other settings
at them, or share a cache path between independent desktop sessions.

Each call validates the complete PNG before writing any files or settings.
It serializes updates, stages a private immutable digest-named payload,
then reads back both live settings. An unchanged frame already referenced
by both keys is not applied again. Unreferenced managed history is pruned
at the next call, not immediately after a wallpaper change. Both preceding
light/dark references survive a transition, so there are normally two
managed frames and at most three if the prior keys referred to different
images. A failed or interrupted apply retains both referenced files and the
candidate; the next attempt checks the actual settings before cleanup.
The adapter never guesses based on an mtime, never selects another desktop
automatically, and touches only its own private cache.

## Headless check and native gate

Run `presenters/linux/tests/check.sh` on Linux with Gio and
`glib-compile-schemas`. Tests set a temporary keyfile backend, unset session
D-Bus, and confirm the public `--apply` route refuses that environment.
Mocked failures cover last-good retention, corrupt PNGs, concurrent
publishers, temp recovery, cache ownership, and content deduplication.

The first native guest test is against a disposable GNOME Wayland session:
save then restore both original keys; check an actual Xplanet frame in
light and dark style; switch between backgrounds; inject render failure,
interrupted publication and dconf write refusal; verify the visible desktop
remains usable. Check scaling/placement and live GNOME/dconf behavior
before wiring it into startup. No GNOME compositor or settings of the
working session were exercised during headless verification. KDE, other
compositors, per-monitor scenes, schedules, and lock screen are out of scope
for this adapter.

- [GNOME background schema](https://github.com/GNOME/gsettings-desktop-schemas/blob/master/schemas/org.gnome.desktop.background.gschema.xml.in)
- [Gio Settings delayed apply](https://docs.gtk.org/gio/class.Settings.html#delay-apply-mode)
