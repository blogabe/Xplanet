# Edit renderer v2 scenes

Use the declarative editor when you want to work directly with a renderer
v2 JSON scene. It does not convert or change the older `xp.conf`/`xp.def`
views, and nothing in this editor starts the wallpaper or updates settings.

```sh
./scripts/xplanet.sh config --scene /path/to/earth.json \
    --renderer /path/to/rust-build/xplanet
```

If the private Configurator runtime is not ready, prepare it explicitly
with `./scripts/xplanet.sh config --prepare`.

Choose an existing JSON document or a new filename in an existing
directory. A new file starts with a small solid-color Earth scene.
**Validate** (F6) shows the renderer's own camera, document and asset
diagnostics. **Preview** (F5) renders the current draft into a private PNG.
**Open PNG** opens the last good preview in the system viewer on macOS.
If rendering fails, the previous preview stays available.

JSON is streamed to the renderer from the editor, so validation and
preview work before the file exists. Asset paths are relative to the
scene's directory. This is not a sandbox: only open scenes whose
references you trust, including symlinks and legacy layer resources.

**Save copy** writes to a new JSON filename in the same directory so
relative assets still work. It will not overwrite a file or symlink.
A copy can hold unfinished edits; use **Validate** to check it. The
editor does not automatically save or activate a scene. Preview limits
are 40 MiB encoded and 16 Mi pixels; for larger scenes, use the renderer
CLI directly. The original Configurator mode is still available with
`config` or `config --view`.

For an external author’s candidate, use [Review a proposed scene locally](scene-proposal-review.md).
