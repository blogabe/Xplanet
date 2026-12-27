# Edit renderer v2 scenes

Run `./scripts/xplanet.sh config` or choose **Configurator** in management
to open the Xplanet 2 TOML editor. It uses the checkout's v2 renderer and
opens the verified selected project scene. On a stock desktop or a new checkout, it
opens a project-local Earth starter so you can preview and save a copy
without writing into the installed renderer package.

Choose **Browse scenes** to open an editable copy of a shipped Earth, Moon,
Mars, Titan, or Venus scene. Preview uses the checkout's existing assets.
**Save copy** writes a new TOML in the checkout's `config/` directory; it
never overwrites the template or activates the desktop. Save any current
edits before browsing another scene.

Choose **Saved scenes** to reopen a scene from the checkout's `config/`
directory. The picker omits settings files and shipped examples; it does not
look for scenes outside `config/`. Use **Validate** or **Preview** to check
a reopened scene. **Save copy** preserves the original, and opening a scene
never changes the desktop selection. To find an unfinished draft with invalid
TOML, save it with a `.scene.toml` filename or open it directly.

**Camera & time** sets the projection, view latitude and longitude, and
scene clock. **Preview changes** updates the TOML draft and renders it
without saving or changing the desktop. Choose **Live (current UTC)** to
leave out the fixed clock, or enter a **Fixed UTC** timestamp
(`YYYY-MM-DDTHH:MM:SSZ`). Desktop Apply requires a fixed UTC timestamp and
the selected scene stays fixed. For live wallpaper, use the custom desktop
scene with `[desktop].live = true` in `config/launcher.toml`. That option does
not override a reviewed selection. Use the TOML editor for unusual table
layouts, advanced camera settings, or a clock with an explicit seed that
would need to be removed for live time.

**Replay** previews a UTC range without changing the draft or the desktop.
Enter start, end, and seconds per frame. Jump to a frame number or use
**Previous** and **Next** to step, then **Open PNG** to inspect the last
successful frame. Replay uses the scene renderer's explicit-time preview
command; use a renderer with `--replay-frame` support. The ordinary
**Preview** button still follows the scene's live or fixed clock.
Replaying the clock does not retrieve historical maps, clouds, or markers;
use recorded assets when the scene needs them.
See the [eclipse replay](eclipse-replay.md) for editable cues and the
[portable bundle](replay-bundles.md) for offline assets.

**Replay → Voyager 1** opens a separate offline mission atlas with Play,
Pause, chapter jumps, a seek bar, and an ecliptic height profile. It runs
from liftoff through the published heliopause date using a pinned
[Horizons trajectory](../../config/replays/voyager-1/sources.md). The plot
zoom and chapter pacing follow the mission TOML. It is not the spacecraft's
camera or a renderer scene, and it does not require CSPICE or change any
scene or desktop settings. The first hour has no JPL position; the player
shows the launch chronology until the first sample.

From the checkout root you can also create a portable player:

```sh
PYTHONPATH=scripts python3 -m configurator.mission_replay --output Voyager-1-Replay.html
```

You can also open a specific TOML scene, including one created by the importer.
JSON remains supported for machine-authored scenes. The editor does not
change older `xp.conf`/`xp.def` views or start the desktop display.

With a renderer that supports authored `maps.quality`, set `quality = "linear"`
under `[maps]` to opt in to linear-light texture processing. Omitting the
field retains the legacy profile. The published 2.2.4 renderer rejects the
explicit key (including `"legacy"`). Configurator checks the selected
executable's machine `--capabilities` report for `scene_features` containing
`"maps.quality"` before Validate, Preview, sequence export, or desktop review.
An absent or non-list value advertises no new features; unknown or malformed
individual IDs do not invalidate recognized IDs. A failed machine probe is
not proof of absent support: retry Validate or Preview without reopening.
See [capability negotiation](diagnostics.md#authored-scene-feature-negotiation).
The same version string is not sufficient; the actual binary is checked.
Existing scenes without the field do not require this capability. Native validation still
owns the settings' value and rendering semantics. Camera & time preserves
the setting.

More authored camera placement, track sampling, appearance/status, and
inherited body-grid controls are also independently negotiated, never inferred
from the version number. In particular, status label options require compiled
FreeType. Existing scenes do not require new IDs; see [additional camera,
appearance, and layer controls](diagnostics.md#additional-camera-appearance-and-layer-controls).
A renderer and launcher can still be upgraded separately.

A compatible newer renderer also accepts these optional primary-map controls
under `[maps]`:

```toml
day = "regional-day.png"
bounds_deg = [40.0, -130.0, 20.0, -100.0]
bounds_fallback_rgb = [255, 255, 255]
cloud = "ssec-cloud.png"
cloud_ssec = true
```

Bounds are north, west, south, east in degrees. North must exceed south;
both latitudes are within ±90°, and the signed longitude span must be
nonzero and no larger than 360° in magnitude. Bounds require a day image;
the optional outside-region color defaults to white. SSEC decoding is
off by default and requires day and cloud images when enabled; the
renderer validates the raw SSEC cloud image is 640 × 350 pixels. With
bounds and SSEC together, legacy map resizing semantics apply, not
geographic clipping. Omit these three newer keys on older renderers
such as 2.2.4. Configurator requires the exact matching capability ID
for each explicit key, including `cloud_ssec = false`. The selected
renderer remains the authority for field semantics and image dimensions.

The renderer also supports existing optional map tuning fields
`cloud_threshold` (integer 0–255), `cloud_gamma` (positive normal floating
point number, at most 100), `bump_scale` (number 0–100), and
`bump_shade` (integer 0–100). The pack editor now carries those existing
fields as well; confirm your actual renderer supports the settings using
Validate or Preview. Camera & time preserves the authored map controls.

For explicit `layers.satellites` inputs, see
[satellite record negotiation](diagnostics.md#satellite-selector-records).
An older renderer may preview baseline-shaped rows with a legacy validation
warning, but cannot certify their values. Immutable native-certified scene
packs can exchange explicitly approved project bytes with a compatible
renderer. Native schema-2 replay directories and schema-4 fixed desktop
reviews can bind their exact dependencies. Ordinary timeline export and
legacy desktop review remain available with baseline satellite selectors,
including when the renderer is still 2.2.4. These paths do not certify
ordinary asset bytes; legacy replay bundles retain their narrower contract.


```sh
./scripts/xplanet.sh config --scene /path/to/earth.scene.toml \
    --renderer /path/to/xplanet2
```

If the private Configurator runtime is not ready, prepare it explicitly
with `./scripts/xplanet.sh config --prepare`.

Choose an existing TOML or JSON document, or a new filename in an existing
directory. A new file starts with a small solid-color Earth scene.
**Validate** (F6) shows the renderer's own camera, document, and asset
diagnostics. **Preview** (F5) renders the current draft into a private PNG.
**Open PNG** opens the last good preview in the system viewer on macOS
or uses `xdg-open` in a Linux desktop session. If no viewer command is
available, the editor shows the preview path.
If rendering fails, the previous preview stays available.

The draft is streamed to the renderer in its original format, so validation and
preview work before the file exists. Asset paths are relative to the
scene's directory by default. A launcher scene can instead use checkout-relative
paths. From the checkout, preview with that same asset base:

```sh
./scripts/xplanet.sh config --scene config/xplanet.toml --project-root "$PWD"
```

This is not a sandbox. Open scenes only when you trust their references,
including symlinks and legacy layer resources.

**Save copy** writes a new file in the same format and directory, so
relative assets still work. It will not overwrite a file or symlink.
A copy can hold unfinished edits; use **Validate** to check it. The
editor does not automatically save or activate a scene. Preview uses the
scene's actual output size, through native 7680×4320 (33,177,600 pixels),
with a 32,768-pixel per-side limit and a 128 MiB encoded PNG ceiling. The
editor uses temporary disk space and checks the PNG without holding the
decoded image in memory. To export a permanent full-size image, use
`xplanet2 --scene FILE.toml --output NEW.png` (add `--project-root` for
checkout-relative assets). Scene pack attachments have separate, smaller
limits. To bring over a legacy `.conf`, use the [one-time importer](import.md).

### Select a TOML scene for the desktop

In a checkout that has opted into v2, open a TOML scene inside the checkout.
Save a copy first if you changed the draft, then choose **Review desktop
Apply**. The review validates the saved file with the launcher’s configured
renderer and shows the file, renderer, and fixed UTC time before you confirm.

**Apply selection** sets the scene for the next desktop start or restart.
It leaves the running display alone. If the scene file, renderer, or current
selection changes after review, review again before applying. On a renderer
advertising `handoff.native_dependencies.v2` and `dependencies.native.v1`,
the launcher explicitly selects `--toml-handoff-v2`. The schema-4 receipt binds the
exact native dependency report, including actual selected satellite catalogs,
nested files, and missing optional inputs. Static reviewed inputs are verified
before and after each frame; a changed dependency withholds that frame.
This verifies archived inputs at those boundaries, not a filesystem lease
against a concurrent edit and restore. Keep reviewed snapshot files unchanged.
Configured TotalMarker outputs, known live products, and the managed Earth
map alias are not eligible for this static approval. Archive those inputs at
new fixed paths or use the ordinary custom live scene, which is not changed
by this workflow. A legacy v1 review still permits these ordinary changing
inputs, with its limited asset-binding notice. A successful v2-capable review
never silently falls back to v1 when a managed/static input is refused.
The older `--toml-handoff-v1` command remains compatible with existing
launchers and produces legacy schema-3 receipts. Those review the exact
scene, executable and declared kernels, not ordinary map/marker/orbit asset
bytes; the editor and CLI identify that limitation. Upgrading either component
alone therefore does not remove existing satellite/live-asset Apply behavior.
JSON drafts
and scenes outside the checkout are not eligible for desktop Apply.

If the selected receipt is stale, the desktop still refuses to start
instead of substituting another scene. Bare `config` opens the policy base
or a starter as an editable recovery draft and leaves the selection intact.
Run `./scripts/xplanet.sh config --show-toml-selection` to see its ID and
recorded scene. Reopen the scene from **Saved scenes**, or open a specific
file from the checkout root:

```sh
./scripts/xplanet.sh config --scene config/your-scene.toml --project-root "$PWD"
```

Run **Review desktop Apply** again, then restart explicitly. To return to
the custom desktop setting instead, use
`./scripts/xplanet.sh config --use-custom-toml --expect-selected CURRENT_ID`
with the ID reported by the inspection command. Neither step restarts
the desktop.

If Apply was interrupted or reports an uncertain result, run
`./scripts/xplanet.sh config --show-toml-selection` before retrying.
If the checkout reports a selection lock, close all Configurator
sessions and ensure no command is still changing this checkout's
selection. Only then, from the checkout root, run
`rmdir .state/xplanet/toml-selection.lock.d`. This removes an empty stale
lock only. If it fails, stop and inspect rather than remove it recursively.

Plasma's `desktop-plasma run --scene` uses the file you pass, not this
selection. See the [Plasma guide](../../presenters/linux/PLASMA-WAYLAND.md).

To share a standalone scene and its explicitly approved assets, use
[scene packs](scene-packs.md). To list local scenes and packs without opening
their resources, use the [scene registry](scene-registry.md).

For an external author’s candidate, use [Review a proposed scene locally](scene-proposal-review.md).

For a static snapshot with complete native dependencies, use the separate
[native replay directory commands](replay-bundles.md#native-dependency-certified-replay-schema-2).
