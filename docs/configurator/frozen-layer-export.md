# Export selected saved Earth layers

The offline export links TotalMarker's existing v1 layer inventory to
Configurator's existing frozen observation format. It stages an Earth
**quake**, **storm**, or **volcano** snapshot, not a complete scene. Choose
one or more layers explicitly; nothing is switched on or downloaded.

In a development checkout on macOS or Linux:

```zsh
PYTHONPATH=scripts python3 -m configurator.frozen_layer_export \
  --root /absolute/path/to/totalmarker --layer quake --layer storm \
  --output /absolute/path/to/new-snapshot
```

The default config is `config/totalmarker.toml` inside the source root.
Use `--config` to select a different config in that root. Output must be a
new private directory outside the source, with an existing non-symlink
parent. Existing destinations are never overwritten.

- `observations.json` and its flat `observed-*.markers`/`observed-*.arcs`
  files use the existing Configurator frozen-capture format. The manifest
  binds normalized bytes to the saved source digests.
- `layer-inventory.json`, written last, is the existing v1 inventory
  filtered to the selected layers. It retains body, kind, provider,
  publication/observation times, coverage when known, count, freshness,
  retention, and original asset hashes. Operational producer paths are
  redacted. It is an export receipt, not an input to the renderer.
- Both verified geometry and **verified empty** output can be frozen.
  A missing/unverified file is never an empty event set. Stale output is
  refused by default; `--allow-stale` explicitly preserves it as stale
  and does not fetch data. Unknown age stays unknown. Invalid freshness,
  unstable publications, pending journals, and unexpected files fail closed.
- This slice refuses nested marker images (the inventory does not verify
  their bytes), quake-cluster sprites, clouds, NORAD, eclipse, and aurora.
  Those products need separate dependency/clock policies; it does not
  substitute products or derive filenames from text. Normalization and
  256 KiB/4096-row limits are inherited from the existing capture adapter.

The export preserves source colors, not just geometry. It is a frozen
manifest rather than a promise that today's authored renderer can display
every normalized record: without an authored color table it can skip
producer named colors other than red. Validate the visual output before
using a snapshot in that path; a passing JSON validator is not enough.
The basic offline fixture uses red in an authored Earth scene, lists flat
files in `layers.markers` and `layers.arcs`, and uses the renderer's normal
font (`FreeMonoBold.ttf` in the reference build). The snapshot does not
provide runtime fonts or color tables.

The caller chooses the scene clock. A current observation is not an
archive; `--at` controls only the CLI's freshness check, not lookup or
render time. Outputs do not prove source rights, data authenticity or
scientific accuracy. No desktop activation, publication, source recovery,
or automatic archive distribution follows an export.
