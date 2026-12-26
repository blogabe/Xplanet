# Authored v2 scene packs

A scene pack copies an authored v2 TOML or JSON scene, the exact asset bytes you
approve, and a source and license statement for those assets. It does not
render, download data, install anything, or choose a desktop scene. For a legacy `.conf`, [import it first](import.md).

## Export, inspect, import

From the Xplanet checkout, choose a v2 renderer scene and explicitly
review each referenced file below its asset directory. Standalone scenes
use their own directory. For a launcher scene that uses checkout-relative
assets, such as `config/xplanet.toml`, also pass `--project-root /absolute/checkout`
on export. For each asset, record
its SHA-256, source, license, and confirmation that you can redistribute
those exact bytes. For example, an approval document for a scene whose
`maps.day` is `maps/earth.png` might contain:

```json
{
  "maps/earth.png": {
    "sha256": "replace-with-the-actual-64-character-sha256",
    "source": "Original map by the scene author",
    "license": "CC0-1.0",
    "redistribution_confirmed": true
  }
}
```

Use the real digest, for example from `shasum -a 256 maps/earth.png`, and
replace the sample credit/license with the verified terms. No extra
neighboring files are accepted. An asset-free solid-color scene needs no
approval document.

```zsh
PYTHONPATH=scripts python3 -m configurator.scene_pack \
  --export /absolute/scene/view.scene.toml --provenance /absolute/reviewed-assets.json \
  --destination /absolute/shared-earth.xplanet.zip

PYTHONPATH=scripts python3 -m configurator.scene_pack \
  --inspect /absolute/shared-earth.xplanet.zip

PYTHONPATH=scripts python3 -m configurator.scene_pack \
  --import /absolute/shared-earth.xplanet.zip --destination /absolute/imported-earth
```

Use a new destination in an existing real directory. Inspection prints
the verified manifest and writes nothing. Import restores the relative
layout, retains the exact document bytes as `scene.toml` for TOML packs
(version 2) or `scene.json` for JSON packs (version 1), and writes
`scene-pack-receipt.json` with the original archive digest and provenance.
It never uses executables or destination paths supplied by the archive.

The renderer remains the authority for full scene semantics and supported
codecs. Validate after inspection or import with a trusted v2 renderer:

```zsh
xplanet2 --validate --scene /absolute/imported-earth/scene.toml
```

Running this check is a separate explicit action. Neither the pack
inspection nor import claims that the rendered frame matches an image.
Pack previews are limited to 4,096 pixels per side, 8,388,608 pixels total,
and 16 MiB encoded. This limit does not restrict the scene you can pack:
import a larger scene and open it in the Xplanet 2 editor to preview at its
authored size.

## Supported versions and limits

Existing JSON packs retain their version 1 manifest and `scene.json`
member. TOML uses the new version 2 envelope and required `scene.toml`
member. Both contain renderer **scene schema 1**. TOML is copied without
reserializing it, so comments and formatting survive import. Update the
launcher before opening v2 packs with an installed Configurator.

- TOML packs also support the importer's `[target]` table, body styling,
  and an explicit status-label font or observer track. Fonts (`.ttf` or
  `.otf`) and tracks (`.txt`, `.dat` or `.csv`) are direct local assets
  and require the same hash, source, license, and redistribution approval.

- Supports authored renderer scene schema 1, explicit day, night, cloud,
  bump, specular, and background images, a star catalog, and one optional
  explicit named-color palette. Set top-level `"palette": "colors/rgb.txt"`
  to include a portable `.txt` table up to 128 KiB. The exact palette also
  needs hash, source, license, and redistribution approval. It is not
  loaded from an implicit system table, installed, or validated by packing;
  validate the table with a palette-aware renderer. A scene can carry
  local-solar-time and north camera options and twilight/night-shade
  settings as inert scene data. The optional `maps.quality` string may be
  `"legacy"` or `"linear"`; it adds no asset. Explicit quality settings require
  a renderer whose machine `--capabilities` advertises `maps.quality` in
  `scene_features` (published 2.2.4 rejects the key). The pack preview checks
  the actual executable; export and import are data-only. Omit the field for
  legacy behavior and compatibility with older renderers. Optional
  `maps.bounds_deg`, `maps.bounds_fallback_rgb`, and `maps.cloud_ssec`
  are newer primary-map controls; see [their syntax and renderer requirements](declarative-scenes.md).
  The corresponding exact capability ID is required for every explicitly
  present key, including `cloud_ssec = false`. The existing primary-map
  tuning fields `cloud_threshold`, `cloud_gamma`, `bump_scale`, and
  `bump_shade` require no new capability. All seven controls are inert in
  packs, add no implicit asset path, and must be omitted rather than set
  to JSON null. Referenced day/cloud assets still need exact redistribution
  approvals. Native renderer validation/rendering is authoritative for
  the actual scene and asset contents (including SSEC dimensions).
  Importing a pack is not proof of
  renderer support. No native marker, arc, or satellite layers are
  allowed in this pack format yet:
  those formats can have nested asset references that must be enumerated
  before they can be exchanged safely. No automatic staging from
  TotalMarker, guessed dependencies, background updates, or new UI.
- Inputs and outputs use real directories; asset components are opened
  beneath the selected scene with symbolic links and special files
  refused. Names are portable ASCII with forward slashes for
  subdirectories. Case-insensitive conflicts and path traversal are
  refused.
- Maximum 20 MiB for the entire archive. The canonical manifest records
  exact byte lengths and SHA-256 hashes. ZIP members are stored,
  regular, and flat; logical paths are in the checked manifest rather
  than controlled by archive member names. Extras, duplicate names,
  links, encrypted or compressed members, and unsupported schemas are
  refused before publication.
- Import and export stage privately and publish exclusively with one
  atomic operation on supported macOS and Linux filesystems. No
  existing file or directory is overwritten; if the filesystem lacks
  exclusivity the command refuses. A killed process can leave a private
  hidden staging directory, not a partially published visible scene.
- Hashes establish consistency, not authenticity or permission. The
  source and license statements are supplied by the exporter and have
  not been independently certified. Approved assets are copied
  byte-for-byte; embedded comments or metadata may themselves be
  private. Review the scene, credits, assets, and terms before sharing.

These packs can carry fixed- or live-clock scenes. Live-clock scenes render
for the time of use, not the time of packaging. Use a [replay bundle](replay-bundles.md)
for authored replay cues and explicitly archived replay inputs.

This workflow is independent of renderer binaries, default map
distribution, Homebrew packaging, and installation.
