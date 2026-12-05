# Scene studio user guide

For the current Configurator JSON editor, see [Edit renderer v2 scenes](declarative-scenes.md).

The configurator lets you explore Earth, planets and supported moons, preview a
scene, and save a new native Xplanet configuration. It is an editor, not an installer
or a desktop supervisor. **Save**, **select for next start**, and **restart** are
separate operations. Bare `xplanet.sh` opens management; choose Configurator to
enter this editor. The keys below describe the scene studio, not management.

Read this guide inside the studio with **Help / F1**, or print it without starting
Python, installing packages or opening the editor:

```sh
./scripts/xplanet.sh config --help
./scripts/xplanet.sh config --guide
# Optional: page through it yourself
./scripts/xplanet.sh config --guide | less
```

## 1. Open the studio

From a complete checkout, you need Python 3.11+, an installed Xplanet with PNG
support, and the shipped assets. Permanent desktop setup, personal xp.def/xp.conf,
TotalMarker configuration and registered jobs are not required for exploration.

Run `./scripts/xplanet.sh config` in an interactive terminal, or choose
**Configurator** in management. The first time, it offers to prepare a private
environment. Nothing downloads until you answer yes. To prepare separately
or before opening a specific view, run `./scripts/xplanet.sh config --prepare`.
Updates and desktop setup do not download UI dependencies.

```sh
# For a renderer outside PATH, once the environment is ready:
./scripts/xplanet.sh config --renderer /absolute/path/to/xplanet
```

Preparation uses the compatible interpreter from
[Python selection](../python-runtime.md) and installs the exact, hash-checked
Textual dependencies into `.state/configurator/venv`. Both Homebrew and
uv-managed Python can prepare it; there is no global install or PATH change.

The UI venv keeps its original interpreter even if the TotalMarker selection
changes. If that interpreter disappears or the dependency lock changes, move
only the old `venv` aside and run `config --prepare` again. Preserve
`.state/configurator/drafts`. Preparation does not replace an existing venv;
an incomplete environment from a failed preparation may remain for inspection.

## 2. Start from a scene

For a first experiment, choose **Stock scenes…**, filter a name such as
`moon-from-earth` or `saturn-rings`, inspect its summary and **Open selected**. The scene details scroll
separately, so **Open selected** and **Back** stay visible.
Stock files are starting points; your changes save under a new user-scene name.
For offline Moon, Mars, Titan and Venus overlays on the bundled maps, choose
**Planetary stock scenes…** in the studio with a v2 renderer; see
[planetary stock scenes](stock-scenes.md#planetary-stock-scenes-for-xplanet-2).
Their `.def` files use illustrative `/path/to/xplanet` executable and `/xplanet`
asset-root metadata, not installation instructions. Opening a scene retains your
current renderer choice; saving a new copy records that validated executable.
The initial local choice uses an explicit `--renderer` first, then a literal
`XPLANET_BIN` in this project’s `config/xp.def`, PATH, and standard Homebrew
locations. Setup already writes the project setting, including custom prefixes.
Discovery never executes definitions or a renderer; computed/ambiguous settings
need an explicit choice instead of a silent fallback.
`XPLANET_HOME` refers to the project root, not the executable.
**Scene library…** browses your own matching `.conf`/`.def` pairs in `config/scenes`.

You can also open a shipped scene directly:

```sh
./scripts/xplanet.sh config --view "$PWD/scripts/configurator/samples/scenes/moon-from-earth.conf"
```

For visual inspiration, **Gallery recipes…** explains the official upstream examples
and their ingredients offline. **Browse related stock scene** opens a filtered
stock library, not the historical command; inspect it before choosing Open.
Browsing alone preserves the draft. See [coverage and limits](gallery-recipes.md).

Only generated, recognized scenes can be opened as studio drafts. Arbitrary
`xp2.conf`/`xp3.conf` files may instead need **Inspect native files…** or the
bounded **Edit native values…** tool. A valid working configuration can be
unsupported by the editor. It is not executed, repaired or silently converted.
Opening a valid scene replaces the current draft and resets undo; sources stay
unchanged. Save or explicitly keep a recovery draft first if necessary.

## 3. Move around and change settings

A blank scene starts at the primary macOS display's current backing-pixel size.
The geometry control shows both backing pixels and logical points (which differ
on Retina/scaled displays), plus other displays. This is a read-only snapshot at
launch; reopening the studio checks again. Saved and stock scenes keep their own
dimensions, and editing the geometry stays explicit. If detection is unavailable
or the primary size exceeds preview limits, the field uses 1920×1080 and explains
why. This does not change macOS display settings or the installation's custom
geometry. Desktop geometry is still reviewed separately in Handoff review.

Use the mouse, **Tab / Shift-Tab** to move focus, and **Enter** to activate buttons.
For a focused selector, Enter/Space/Up/Down opens its choices; arrows and Enter
choose an item. Scroll with the mouse wheel/scrollbar or Page Up/Down in the scroll
area. There is no required wizard order: revisit sections freely.

Choose the **target**, then the view/camera. **Space** is the non-projected view;
rectangular and orthographic are map projections. Space offers observer origins,
radius or field of view. A body-origin viewpoint is from that body's centre,
not its surface. The separate lunar orbital camera has explicit limitations.

Irrelevant controls hide while retaining their choices. Invalid retained values
are exposed for correction. **Configuration health** explains blocking conflicts,
warnings and information; it does not refresh a provider or certify astronomy.
**Review changes** compares against the loaded/last saved baseline.
**Undo / Redo** (Ctrl-Z / Ctrl-Y) handles session edits, including invalid text.

For a first planetary experiment, open `saturn-rings`, change framing or observer
latitude, then preview. For Earth, try `earth-september` and change the map family,
month, night texture or grid. See the [settings reference](reference.md) and
[stock scene catalogue](stock-scenes.md).

## 4. Preview and compare

**Preview** renders one temporary PNG; **Open latest** explicitly opens it in the
external image viewer. Each attempt has a 30-second render wait budget and
owned-process cleanup. The studio does not display a continuously updated image
inline. **Export latest…** makes an explicit durable copy in a new chosen directory,
with an image hash and receipt; it does not rerender or overwrite anything.
A later failure/cancellation keeps the previous successful image, labeled
when the active settings or executable no longer match. **Compare…** describes
the last two successes, including camera, time, renderer and completion timestamp;
it does not align or diff pixels. A matching Now image still shows a past instant.

**Diagnose resources** performs an explicit finite renderer diagnostic and capability
probe. Outside the editor, use `xplanet.sh diagnostics` explicitly; see the
[diagnostic guide](diagnostics.md#renderer-support-outside-the-studio). Read its evidence rather than assuming a missing map and a missing compiled
feature are the same problem. A reported unknown is not proof of unsupported code.

**Framing sheet…** separately reviews three radius/FOV variants at one epoch,
then renders three 1920×1080 images. **Open framing sheet** opens their temporary
local HTML grid explicitly. Framing comparisons use static body-centre space views;
it refuses active current-data captures and lunar orbital cameras. It is not
animation or an image-difference tool. **Imagery month sheet…** instead compares
three explicit months from the selected bundled Earth map family, holding camera
and scene time constant. Stock maps have no monthly variants; current observational
layers are refused rather than re-dated. See [comparison limits](comparisons.md).

All preview/contact-sheet files are temporary and disappear on editor exit.
An external viewer may retain already loaded pixels. Nothing replaces wallpaper,
starts desktop jobs or runs providers.

**Export comparison sheet…** keeps the complete set as PNGs plus static local HTML.
The default destination is a new directory under `output/exports/`, created only
after export confirmation. Source previews are temporary; exported copies survive
editor cleanup. Native scenes still save under `config/scenes/`. Exported
images are snapshots, not portable scene files or new observations. See
[durable exports and limits](export.md).

For eclipse paths, **Import local NASA-format path…** reads an explicit local table
and a claimed official event reference without fetching it. Format, hash and event
consistency are evidence about supplied content, not proof of NASA authorship.
Review coverage, then choose matching Fixed UTC, including a midnight
rollover only with an explicit independently supplied first-row UTC date; Now retains but omits the prediction. Frozen NORAD can retain bounded PNG
icons for Now previews, while active NORAD desktop handoff remains unavailable.
See [astronomy capture policy](astronomy-capture.md).

## 5. Save a new scene and continue later

Choose a new destination such as `config/scenes/my-moon.conf`, then review and
confirm **Save & continue…** or **Save & close…**. Names use 1–48 ASCII letters,
digits, underscores or hyphens. Existing names and case aliases are refused.

Saving creates a matching `.conf`/`.def` pair and any scene-prefixed associated
files. Keep them together; do not rename only half a pair. A destination without
`.conf` uses the supported legacy new-directory format. Save-as-new never
replaces your original configuration.

Save & continue keeps undo, captures and previews, establishes the saved copy
as the clean baseline and proposes another name for the next copy. Later Undo
does not delete a saved copy. Reopen through Scene library
or `--view` to resume; cross-session undo history is not restored. For example:

```sh
./scripts/xplanet.sh config --view "$PWD/config/scenes/my-moon.conf"
```

Older frozen observations with escaped labels or scalar transparency values
are refused without rewriting the source. Start a new draft and recapture
corrected producer output; see [observation compatibility](observations.md#save-and-reopen).

## 6. Leave, interrupt or recover

| Key/action | Result |
| --- | --- |
| F1 / Help | Read this guide; F1 or Escape returns to the previous screen. |
| Ctrl-C during owned work | Request cancellation of preview/capture/set/export or filesystem work; stay in the editor once reconciled. |
| Another Ctrl-C during cancellation | Request emergency exit. Owned filesystem writers/cleanup must finish before exit; this is not always immediate. |
| Ctrl-C while idle | Exit promptly using completed recovery checkpoints; recent edits may be absent. |
| Ctrl-D / Ctrl-Q / main Escape / Cancel | Request exit; dirty drafts offer Keep editing, Keep recovery draft and exit, or Discard. |
| Escape in a dialog | Normally returns from that dialog. |

An exit request during dirty active work opens the choice first. **Keep editing**
leaves that work running or retains its completed result. Confirming exit cancels
and awaits owned work before keeping/discarding recovery. A save that already
published a copy remains saved; cancellation does not roll it back. Some bounded
native inspection/copy and final publication checks remain synchronous, so slow
filesystem work can delay signal handling. See the detailed interruption limits.

Private draft recovery is debounced under `.state/configurator/drafts`. It retains
raw invalid inputs, inactive choices, baseline and frozen captures with a bounded
budget and separate concurrent sessions. Native files are never autosaved.

Choose **Recovery drafts…**, **Inspect checkpoint**, then explicitly recover or
discard. An older fallback checkpoint is clearly identified. The local executable
stays selected unless you opt in to restoring recorded text; recovery never runs it.
Undo stacks, previews and transient dialog forms are not recovered. Open editable
forms therefore require explicit discard/continue when leaving. Source files,
provider state, selected scene and jobs are never replayed. See [recovery, keys and
failure limits](recovery.md).

## 7. Use a scene as the desktop—only when you choose

Saving alone changes no desktop selection. **Handoff review…** uses an already
saved named scene: review its local renderer, geometry and resources; export and
check the review bundle; then explicitly review and confirm selection. Unsaved
editor changes are not part of that saved-scene review.

**Apply selects an immutable revision for the next start. It does not restart.**
Inspect it with **Selected scene…** or:

```sh
./scripts/xplanet.sh config --show-selection
```

Restart through management/the lifecycle CLI only when ready; it removes the
managed job and stops your normal/configured Xplanet processes, including finite
renders, before starting the selected desktop. Arbitrary historical executable
names are not discovered. A running display does not
silently adopt library edits. No selector preserves custom configuration behavior; an invalid
selector fails clearly rather than falling back. For exact export/selection/restore
commands, see [Apply and guarded recovery](apply-design.md).

## Limits and where to look next

- Fixed scene time changes geometry, not imagery dates. Bundled maps/clouds are
  static imagery; current-derived clouds, storms, quakes and volcanoes are Now-only.
  Frozen captures use existing verified output without refreshing it.
- Body shapes, textures and backend approximations are not scientific/event
  certification. There is no general Hide control or arbitrary trajectory editor.
- Recovery/preview bounds are not hard guarantees against filesystem stalls,
  SIGKILL or power loss. Live desktop, fresh-login and UTM validation remain separate
  from automated, real-terminal and finite-render evidence.

| Need | Reference |
| --- | --- |
| Detailed controls, saved formats and resources | [Configurator reference](reference.md) |
| Missing feature, binary or map | [Diagnostics](diagnostics.md) |
| Planet/moon coverage and dates | [Planetary limits](planetary.md) |
| Existing clouds/events and freshness | [Frozen clouds](cloud-capture.md), [observations](observations.md) |
| Preserve a custom configuration | [Native inspection](import.md), [literal copies](native-values.md) |
| Installation, scheduling and desktop commands | [Management](../management.md) |

## Share a generated scene

**Export saved scene…** and **Import scene archive…** use the
[scene exchange workflow](exchange.md) for saved settings and recognized
local annotations with hashes. Export excludes unsaved draft changes; import creates
a new copy, then offers an explicit Open with dirty-draft protection. The CLI also
remains available. Bundled
maps stay references; frozen provider captures are excluded from exchange v1.
It does not execute imported files or select a desktop scene.

## Frozen astronomy layers

Earth scenes can explicitly capture existing TotalMarker NORAD selectors/TLEs and
dated eclipse paths. NORAD is Now-only for editor preview; eclipse display requires
matching Fixed UTC. Inactive captures remain saved, but active NORAD desktop handoff
is refused because runtime expiry is not enforced. No producer refresh or automatic
activation occurs. See [capture steps, time policy and limits](astronomy-capture.md).

## Installed sky and planetary labels

Use the [installed annotation workflow](installed-annotations.md) for bright-star
labels, constellation lines, Apollo sites and historical Mars names. Import is
explicit and read-only for the installed package; saved scenes own bounded snapshots.
Read the [advanced astronomy limits](advanced-astronomy-assessment.md) before
interpreting atmosphere, flyby or external-ephemeris examples.


### Work with authored Xplanet 2 scenes

Open a renderer TOML document, including one written by the legacy importer:

```sh
scripts/xplanet.sh config --scene /absolute/earth.scene.toml \
  --renderer /absolute/path/to/xplanet2
```

The [declarative editor](declarative-scenes.md) validates and previews
the draft without changing the desktop. Save Copy keeps its TOML format.
JSON scenes remain supported. Use [scene packs](scene-packs.md) to share
the exact scene and only the assets you have explicitly approved.

### Preview a scene pack without applying it

```sh
scripts/xplanet.sh config --preview-pack /absolute/scene.zip \
  --renderer /absolute/path/to/xplanet2 --destination /absolute/new-preview.png
```

This verifies the pack and renders it to a new PNG using an explicitly
chosen local v2 renderer. It does not open the editor, change desktop
selection, or overwrite an existing file.
