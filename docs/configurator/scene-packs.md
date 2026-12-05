# Authored v2 scene packs

A scene pack copies an authored v2 JSON scene, the exact asset bytes you
approve, and a source and license statement for those assets. It does not
render, download data, install anything, or choose a desktop scene. For
ordinary Configurator-generated `.conf`/`.def` pairs, use the separate
[native exchange](exchange.md) workflow.

## Export, inspect, import

From the Xplanet checkout, choose a v2 renderer JSON scene and explicitly
review each referenced file below its directory. For each asset, record
its SHA-256, source, license and confirmation that you can redistribute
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
  --export /absolute/scene/view.json --provenance /absolute/reviewed-assets.json \
  --destination /absolute/shared-earth.xplanet.zip

PYTHONPATH=scripts python3 -m configurator.scene_pack \
  --inspect /absolute/shared-earth.xplanet.zip

PYTHONPATH=scripts python3 -m configurator.scene_pack \
  --import /absolute/shared-earth.xplanet.zip --destination /absolute/imported-earth
```

Use a new destination in an existing real directory. Inspection prints
the verified manifest and writes nothing. Import restores the relative
layout, names the document `scene.json`, and writes
`scene-pack-receipt.json` with the original archive digest and provenance.
It never uses executables or destination paths supplied by the archive.

The renderer remains the authority for full scene semantics and supported
codecs. Validate after inspection or import with a trusted v2 renderer:

```zsh
xplanet --validate --scene /absolute/imported-earth/scene.json
```

Running this check is a separate explicit action. Neither the pack
inspection nor import claims that the rendered frame matches an image.

## Version 1 boundaries

- Supports authored renderer scene schema 1, explicit day, night, cloud,
  bump, specular and background images, a star catalog, and one optional
  explicit named-color palette. Set top-level `"palette": "colors/rgb.txt"`
  to include a portable `.txt` table up to 128 KiB. The exact palette also
  needs hash, source, license and redistribution approval. It is not
  loaded from an implicit system table, installed or validated by packing;
  validate the table with a palette-aware renderer. A scene can carry
  local-solar-time and north camera options and twilight/night-shade
  settings as inert JSON. No native marker, arc or satellite layers are
  allowed in this pack format yet:
  those formats can have nested asset references that must be enumerated
  before they can be exchanged safely. No automatic staging from
  TotalMarker, guessed dependencies, background updates or new UI.
- Inputs and outputs use real directories; asset components are opened
  beneath the selected scene with symbolic links and special files
  refused. Names are portable ASCII with forward slashes for
  subdirectories. Case-insensitive conflicts and path traversal are
  refused.
- Maximum 20 MiB for the entire archive. The canonical manifest records
  exact byte lengths and SHA-256 hashes. ZIP members are stored,
  regular and flat; logical paths are in the checked manifest rather
  than controlled by archive member names. Extras, duplicate names,
  links, encrypted or compressed members and unsupported schemas are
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
  private. Review the scene, credits, assets and terms before sharing.

This workflow is independent of renderer binaries, default map
distribution, Homebrew packaging and installation.
