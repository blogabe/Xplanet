# Xplanet 2 configuration

The launcher reads its scene from `config/xplanet.toml` and its own settings
from `config/launcher.toml`. For a first run, copy
`config/xplanet.example.toml` to `config/xplanet.toml`, then run
`scripts/xplanet.sh setup`. If an existing launcher policy selects the installed
stock scene, switch its `[desktop].scene` to `"config/xplanet.toml"` to use
the copy. `config/earth` stores personal map markers,
and `config/totalmarker.toml` configures the source jobs.

Setup or the first successful start records the discovered v2 executable
in the checkout's private `.state/xplanet/renderer.path`, so launchd and
scheduled map jobs do not need your shell's PATH. A project-packaged
`xplanet2`, a standard Homebrew install, or an executable on PATH can
provide the initial binding. The initial executable must support
the native v1 policy protocol; the launcher does not use Python or source
a shell file to discover a renderer. Once a policy reader is available, set an absolute `[renderer].path` in
`launcher.toml` to use a different build. If the bound installation has
moved or disappeared, review and remove that one state file, then rerun
setup with the intended executable. This does not change your shell or
another checkout.

Copy [launcher.example.toml](../config/launcher.example.toml) to
`config/launcher.toml` if missing and you want to override a default. To rotate
the included monthly Earth maps, prepare `config/xplanet.toml` as above and
edit these settings in the existing policy (do not duplicate tables):

```toml
schema_version = 1

[desktop]
scene = "config/xplanet.toml"

[maps]
monthly_set = "world.topo"
```

Point `maps.day` in `config/xplanet.toml` at `images/earth.png`. Paths in
launcher scenes resolve from the checkout root. `xplanet.sh earth`
updates that same link when invoked manually or by the monthly job. A scene
that points directly to a named map file keeps that texture regardless of
what the monthly job does. Set `[desktop] live = false` to freeze the
wallpaper at the scene's UTC time. The stock scene requires a live clock
and cannot be combined with a monthly map, reactive policy, or watch list.

Preview and render select the same scene and clock as the desktop,
including a configured `[desktop].reactive_policy`. They write one
PNG at the selected scene's authored size. A checkout using only a
reactive policy does not need a separate `config/xplanet.toml`.
Use `scripts/xplanet.sh preview --at YYYY-MM-DDTHH:MM:SSZ` to check a
particular UTC instant without changing the desktop or jobs.

On macOS, opt into literal desktop placement with
`placement = "+300+0"` under `[desktop]`. The presenter copies the authored
`[output]` size without scaling onto each display's black canvas. The signed
offsets count drawable pixels from left and top; negative signs measure
from right and bottom, including `-0`. Out-of-bounds pixels are clipped.
The setting affects desktop presentation only, not previews or exported
frames. Omit it to fill each display. Placement requires the matching renderer and
macOS presenter and cannot be combined with a reactive policy. In full-screen
mode, if a scaled macOS backing exceeds the render budget, the presenter
renders at the logical display size when that fits. The wallpaper still
fills the display; this is not native 8K rendering.

Alternatively, set `fit = "contain"` under `[desktop]` to center the
authored aspect ratio on each macOS display without cropping or stretching.
For example, a 2:1 scene fills an ultrawide display vertically and leaves
equal side margins (within one drawable pixel). The desktop uses the
display's logical size for its labels, then renders them at the fitted pixel
density. Use either `fit` or `placement`, not both. Centered fit needs the
matching renderer and presenter, uses one-shot PNG, and is not available
with `reactive_policy`. It does not change authored previews or exports.

The default desktop transport is one-shot PNG. Set
`transport = "warm-png"` under the `[desktop]` table to opt into the persistent CPU worker.
`warm-rgbx` is also available for canvases within the negotiated frame
limit. Both the renderer and adjacent presenter must advertise support;
otherwise the launcher uses one-shot PNG. Reactive policies remain on
one-shot PNG. The public start command validates before changing
launchd state. The job's first completed frame establishes render
readiness without decoding the same inputs again in a separate job
preflight; launchd accepting start is not proof that a frame has appeared.

To bring over a 1.x `.conf`, [import it once](configurator/import.md) from a
staged copy with the old assets. Review anything that the importer cannot carry
over, copy the resulting TOML scene to `config/xplanet.toml` without moving its
assets, and preview it before selecting it for the desktop.

After a Configurator review, Apply stores a native versioned receipt for
the saved scene and the effective renderer. The launcher verifies that
receipt without the Configurator or its Python environment. A changed
scene, a replaced renderer (even with identical bytes), or an old
pre-native receipt requires a fresh review and explicit Apply. Restart
refuses before stopping the current desktop in these cases. Bare `config`
opens a recovery draft without replacing the receipt. See [desktop
selection recovery](configurator/declarative-scenes.md#select-a-toml-scene-for-the-desktop)
to reopen and apply the intended scene.

A checkout can still have a scene selected with Xplanet 1.x, named
`config/desktop.scene` (without `-v2`). It blocks preview, render, desktop
start, review and a renderer update until you move that file out of `config/`.
Keep it as a backup; nothing else has to change.
