# Configurator diagnostics

**Validate** uses the selected renderer to check camera, document, and
asset references. It is not a rendered preview. **Preview** shows the
last successful PNG until a new render succeeds. See the
[editor guide](declarative-scenes.md) for bounds and asset roots.

<a id="renderer-support-outside-the-studio"></a>

## Renderer support outside the editor

Run this from the checkout:

```sh
./scripts/xplanet.sh diagnostics
./scripts/xplanet.sh diagnostics --verbose
./scripts/xplanet.sh diagnostics --renderer /absolute/path/to/xplanet2
```

The default report resolves the renderer and scene that the next start would
use, compares it with the executable on PATH, and reports what the scene
validator and advertised desktop capabilities establish. This is read-only
and does not identify a running process. It does not render a frame, run a
provider refresh, activate the desktop, or install anything. Reactivity,
legacy scene resources, and Plasma's explicit foreground arguments may need
a separate platform check. An invalid desktop selection is not replaced
with a PATH fallback. With no desktop config, PATH is marked as a fallback;
`--renderer` tests only the explicit choice.

A missing marker or ground-arc file is an input issue, not evidence of
unsupported renderer features. In 2.2.4, the renderer warns and skips an
absent overlay in both scene validation and rendering. Check whether
TotalMarker has published the file if you expected to see it. Diagnostics
does not change the scene or run refresh.

The version probe first asks the trusted local executable for the structured
`--capabilities` report, with `--version` and `-version` as legacy
diagnostic fallbacks, using a private temporary HOME and workspace. Version and presenter probes have a
five-second wait budget and scene validation has fifteen seconds; owned
process cleanup and bounded output draining can add time. This is not a
sandbox for untrusted executable or legacy shell configuration. The
existing compatible Python selection is required, but Textual is not.

`--verbose` includes the resolved path, file identity, UTC, and bounded raw
version evidence. Review local paths before sharing. To explicitly record
evidence and read it later:

```sh
./scripts/xplanet.sh diagnostics --save
./scripts/xplanet.sh diagnostics --show --verbose
```

Only `--save` writes the private owner-only
`.state/configurator/binary-evidence.json`. The management menu asks before
doing this. It records the last completed version probe, not a success
log. `--show` never executes a renderer or resolves desktop policy. With
`--renderer` it can compare saved metadata with that explicit choice;
without it, the evidence is historical. A match is not a fresh byte audit.

Exit 0 means the version report was recognized and no definite scene or
desktop failure was found, or the requested saved evidence was usable.
Untested conditions such as live rendering can still appear in the report.
Exit 1 means the report was inconclusive or stale, or an input or desktop
requirement failed. Exit 2 means resolution, storage, or inspection failed.

## Authored scene feature negotiation

New authored settings may require a stable feature ID in the renderer's
schema-1 machine `--capabilities` JSON report. IDs are case-sensitive,
dot-separated, lowercase ASCII names (segments begin with a letter, then
letters, digits, or underscores); an entire later segment may be `*` for a
per-entry table. IDs are at most 128 ASCII characters. A stable ID is never
redefined: a changed contract gets a new ID. Do not infer these capabilities
from the version number or legacy `--version` text.

The launcher recognizes `maps.quality` when either explicit authored value
(`"legacy"` or `"linear"`) is present. It also recognizes the three
primary-map IDs `maps.bounds_deg`, `maps.bounds_fallback_rgb`, and
`maps.cloud_ssec` whenever their matching setting is explicitly present
(including `cloud_ssec = false`). Omitting these keys retains compatibility
with older renderers. Existing `maps.cloud_threshold`, `maps.cloud_gamma`,
`maps.bump_scale`, and `maps.bump_shade` do not require new IDs. Only the exact known IDs in the optional
`scene_features` JSON array advertise support. Duplicate IDs are benign;
unfamiliar or malformed entries are skipped individually. A missing or
non-array value advertises no new scene features. The entire machine report
must be valid JSON and fit in the 32 KiB probe envelope; the launcher
considers the entire bounded array, rather than imposing a separate count
limit that could hide a recognized ID in a future report.

When a scene requires an ID, a successful machine report without it is
reported as unsupported. If the machine report cannot be read, is
truncated, fails, or exceeds its timeout, the editor reports that
capabilities could not be read. Retry without reopening; the error is not
cached. Valid reports are cached in an editor session against the checked
executable's path, identity, and SHA-256, not its version. The native
renderer remains responsible for validating setting values and rendering.


### Additional authored settings

The selected renderer must advertise the exact requested feature, including
an explicit empty or false value. JPL ephemeris uses `ephemeris.jpl_file`;
body-scoped maps and lighting use `system.body_appearance.v1` whenever the
scene names `[system.defaults.maps]`, `[system.defaults.lighting]`, or maps /
lighting under an individual body. Existing body name/color/magnification
settings alone do not request the new feature. Top-level, inherited, or
individual-body Rayleigh lighting uses the independent `system.body_rayleigh.v1`
ID, including an explicit disabled scale. A nested Rayleigh field also
requires the body appearance capability. Native local validation/rendering
can use active recipes; their at least 274 present dependencies exceed
portable pack and replay asset-count limits. `layers.spice_annotations`,
`camera.observer_naif_id`, and `camera.aim_naif_id` are separate, conditional
SPICE IDs, and a valid machine report must also identify a CSPICE-compiled
renderer. JPL does not require CSPICE. No settings are inferred from a version
banner. Native validation still owns all value, coordinate, body/host, path,
coverage, and combined-scene restrictions. The launcher checks the same IDs
before local validation/preview, sequence export, desktop diagnostics, and
native dependency-certified pack staging.

### Additional camera, appearance, and layer controls

Explicit authored camera keys `observer_opposite_body`, `observer_orbital_plane`,
`projection_latitude_deg`,
`center_px`, `path_relative_to`, `aim_along_path`, `separation_body`,
`separation_deg`, `observer_track_mode`, `observer_track_clamp`, and
`grs_longitude_deg` require their matching `camera.*` IDs. The renderer
validates each projection, observer, track format, boundary, and option
combination. Existing track files keep their normal native dependency rules.

The selected renderer likewise advertises `layers.arc_spacing_deg`,
`layers.arc_thickness`, `layers.sun_glare_ratio`,
`layers.star_base_magnitude`, and `layers.star_log_step` independently.
`system.body_grid.v1` governs grids under `system.defaults.layers` and
`system.bodies.<body>.layers`; existing top-level grid syntax is unchanged.
Status settings `label.title`, `label.body`, `label.altitude`, and
`label.utc` additionally require the renderer's machine report to declare
actual compiled FreeType support. Native validation and rendering own the
font, text, and field semantics. A successful native review/preview is
stronger evidence than an asset path being readable.

Mixed numeric observer/aim providers require `camera.numeric_mixed.v1` and
compiled CSPICE, in addition to the relevant provider-specific IDs. A direct
NORAD observer using a non-globe projection (or a direct NAIF observer using
a projection other than globe/rectangular) requires
`camera.numeric_projection.v1`. Existing direct camera combinations and
omitted new fields require no new capability. Numeric path observers or
typed NAIF/NORAD path references use `camera.numeric_path.v1` for an
active path-north or along-path aim; explicit `camera.path_relative_naif_id`
and `camera.path_relative_norad_id` have their own IDs. NAIF requires a
CSPICE build; the native renderer checks the corresponding kernel/catalog.
These are presence and combination checks only, not a second geometry parser.

### Satellite selector records

Global `layers.sky_markers` is separate from ground markers, requires its
own feature ID, and adds up to 16 selector files to the bounded record
preflight. It uses declination/right ascension or pixel positions; named
directions require a ground host, so the native renderer rejects named-body
sky rows rather than demanding a ground capability. Native v2 packs bind
the sky selector and its referenced row assets.

Scoped satellite selectors under `system.defaults.layers.satellites` or
`system.bodies.earth.layers.satellites` require `system.body_satellites.v1`
in addition to the body-layer capability. The original renders satellites
only on physical Earth (including as a companion in a globe scene).
Each explicitly referenced selector and adjacent catalog is included in
the bounded preflight, regardless of which body is the target; native
validation owns inheritance, host restrictions, and flat-scene visibility.
Legacy transports refuse these native selector bytes when they cannot bind
them; native v2 receipt and pack use the same verified selector/catalog
roles as the prior explicit top-level satellite feature.

The stable ID `records.satellites.diagnostics.v1` advertises located native
satellite-row diagnostics, **not** support for every legacy setting. The
launcher scans explicit `layers.satellites` files for a conservative lexical
subset of published 2.2.4 (9cd1a39), with quoted names, braced values, and
comments recognized as token boundaries. Unknown keys, ignored `trail_output`, and ambiguous malformed syntax
need a renderer that advertises the diagnostics ID. Explicit v2 syntax
(`circle`, `arc_thickness`, brace titles, title/setting before catalog ID)
requires the separate `records.satellites.v2` ID: diagnostics alone are
not evidence that the option is applied. The ordinary and sky arc tables
use `records.arcs.v2` for `arc_thickness` or options interleaved before
the four endpoint coordinates. Marker and optional marker records use
`records.markers.v2` for `radius`, `min_radius`, `max_radius`,
`min_radius_for_markers`, `lang`, and title/options before the two
coordinates. `lang` is recognized with a located not-applied warning,
not language rendering. `position=Sun` (a full catalogue body name)
requires the independent `records.markers.body_position.v1` capability;
marker v2 grammar alone does not provide named positions. Native validation
checks coordinate and host compatibility. When `camera.light_time = true`
with named-body markers, `records.markers.body_position.light_time.v1` is
required separately; unsupported framing or provider combinations remain
native refusals. Explicit `camera.observer_norad_id`, `camera.aim_norad_id`,
and `camera.norad_catalog` each require their own stable ID, and a NORAD
camera with `light_time = true` additionally requires
`camera.norad_light_time.v1`. `system.body_ground_layers.v1` gates scoped
`system.defaults.layers` and `system.bodies.<body>.layers`; ground markers
and arcs follow the same record grammar checks as the top-level lists;
identical lexical inputs are deduplicated within the bounded 4,096-file
aggregate (including satellite companions) and 64 MiB byte preflight.
Explicit per-body/default annotation styling requires
`system.body_annotation_style.v1`; an authored font is validated by the
renderer with its actual FreeType support and exact local dependency.
With compiled CSPICE, a signed NAIF observer or aim with light time
requires `camera.naif_light_time.v1`, and a nonempty explicit SPICE
annotation list with light time additionally requires
`layers.spice_annotations.light_time.v1`. An empty list does not request
the latter capability; unsupported projection combinations are native errors.
Named retarded target markers with explicit numeric observer/aim, opposite
observer, orbital-plane observer, observer track, or projections beyond globe, rectangular, Lambert
and orthographic need `records.markers.body_position.light_time_extended.v1`
in addition to the base named-marker/light-time IDs. The renderer refuses
along-path aim or stepped map times where unqualified. Companion named
markers in inherited or explicit non-target body lists require their
independent `records.markers.companion_body_position.v1` ID; original
target-only scoped lists do not require it. Ordinary fixed/named globe
companion light time has the separate
`records.markers.companion_body_position.light_time.v1` ID. Native
validation refuses unqualified compound companion camera modes. The separate
`records.markers.companion_body_position.track_light_time.v1` ID covers
qualified ordinary named-body interpolated/latest track observations; stepped
map epochs and indirect or numeric retarded companion modes remain refused.
Older binaries are refused with file and
line. The renderer owns the actual warnings, errors, and values. No field value, orbit geometry,
or satellite propagation is interpreted in the launcher.

Baseline-shaped records can still be validated or previewed on older
renderers, but an explicit warning identifies their limited validation.
Malformed known values, missing orbit records, and other native semantics
cannot be established by lexical inspection. A generated TotalMarker
selector follows the same rule; its path alone does not establish
trust. For a single Validate/Preview, check selector and adjacent `.tle`/
`.omm.csv` file identity, presence and SHA-256 before and after the
operation. Concurrent changes refuse the result and require a retry.
Preflight is limited to 16 satellite selectors, 16 sky-arc files, 4 MiB
per ground record, 16 MiB per catalog companion, and 64 MiB total.
Ground marker/arc lists retain their ordinary larger limits. Local validation,
preview and ordinary sequence follow explicit internal and external record links
where the native renderer accepts them, binding the target identity and hash
before/after. Native static certification permits contained aliases only and
records the resolved project path, including an optional absent leaf beneath a
linked parent. Unsupported lexical rows use the
baseline limits of 8,192 lines and 511 bytes per row. The scanner still
checks later rows within the bounded file for explicit v2 syntax; the
16-finding diagnostic cap cannot hide a requested feature. Arc and marker inputs
are included in the same file-identity bracket (4 MiB per ground arc
file, 512 KiB per sky arc file, or 4 MiB per marker file). Missing optional
marker files and unpublished ground records are stamped as absent and
native diagnostics remain authoritative. This is a local race check, not a persistent
receipt or an immutable asset snapshot.

Legacy desktop review (`--toml-handoff-v1`, schema-3 receipts) and ordinary
sequence exports retain compatible satellite settings, including links, but
are not dependency-certified. Ordinary sequence checks the explicit record
selection at operation boundaries and warns about incomplete legacy validation.
Old scene-pack formats and legacy schema-1 offline replay bundles retain their
narrower satellite refusal. With `handoff.native_dependencies.v2` and
`dependencies.native.v1`, `--toml-handoff-v2` creates schema-4 fixed desktop
receipts that bind exact dependencies and verify before and after render;
managed mutable producer paths cannot be reviewed as static inputs. v1 remains
available to an older launcher, and old receipts continue to use v1 verification. The opt-in native-certified scene pack
versions use the separate `dependencies.native.v1` operation to exchange
immutable project bytes with explicit approvals, not a mutable live approval.
The separate schema 2 [native replay commands](replay-bundles.md#native-dependency-certified-replay-schema-2)
certify and render immutable dependency snapshots. They do not change the ordinary
Configurator sequence exporter or the static desktop approval contract.
See [native dependency-certified packs](scene-packs.md#native-dependency-certified-immutable-packs). Existing live launcher behavior
and the native renderer's current settings remain unchanged.
