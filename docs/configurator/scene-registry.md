# Local v2 scene registry

The local registry is a read-only list of authored scenes and
[scene packs](scene-packs.md), not a catalog service or an installer.
Use an explicit library directory, separate from the desktop checkout
and from personal files you do not want indexed.

```text
local-library/
  scenes/
    winter-earth.scene.toml
    imported-eclipse/
      scene.toml
  packs/
    afternoon-mars.xplanet.zip
```

```zsh
PYTHONPATH=scripts python3 -m configurator.scene_registry \
  --root /absolute/local-library --sort time
```

Use `--sort name`, `kind`, `body`, or `time`. Use `--kind scene`
or `--kind pack` to inspect only that scope. Both subdirectories
may be absent. The scanner reads only directly named
`scenes/*.scene.toml`, `scenes/*.scene.json`, the fixed names
`scenes/<bundle>/scene.toml` and `scenes/<bundle>/scene.json` written
by the pack importer, and `packs/*.xplanet.zip`. It does
not recursively walk bundles or scan neighboring files. It refuses
links at every opened component and does not follow document asset
references or read an adjacent receipt just because it is present.

The JSON envelope has `schema: "xplanet.local-scene-registry"`,
integer `version: 1`, a sort name, matching entries, and structured
refusals. Each entry has a case-preserving display name and a
library-relative path, content-derived identity, body, projection,
authored scene time when usable, and frame dimensions up to native 8K.
A scene with a live clock has no authored timestamp. A bundle
copied to a different name gets a different logical path but the same
content identity. A pack lists declared asset source, license and
checksums from the manifest; its scene hash can link it to an
already imported copy. Standalone entries have no trusted asset
provenance, even if another file in the same directory claims it.

This index is not semantic renderer validation. Raw scenes are
checked structurally, and safe relative native overlay references
can be counted without opening them. Their presence makes them
unsuitable for portable scene packs. A pack is checked for local
archive/member integrity with the same verifier as import. The
registry computes its local digest, so inclusion **does not** mean
an independently trusted digest was provided or the sender or
license claim was authenticated. Inspect first, and explicitly
validate/run only what you intend.

The registry scans up to 512 names per scope, admits up to 96
candidate paths, and budgets 64 MiB of file contents across a scan.
Individual assets, paths, and manifests have their normal pack or
scene size limits. Oversized/unsafe sources are refused without
blocking other readable entries; an oversize index root is refused
instead of silently dropping arbitrary results. Descriptions and
paths can themselves contain user-chosen names; nothing sends them
anywhere. The local CLI does not persist an index, launch a renderer,
enable a scene, or provide a hosted registry, synchronization,
account search, or AI authoring.
