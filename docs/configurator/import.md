# Import a legacy scene once

The Xplanet 2 editor uses TOML. If you have a legacy `.conf`, work from a
copy of the scene and any relative assets. Do not source the legacy
`.def`: it is shell code. Pass the options you want to carry forward
explicitly to the renderer's importer.

```zsh
xplanet2 --import-legacy config/xp.conf --write converted.scene.toml -- \
  -target earth -projection orthographic -date 20261204.034200 \
  -geometry 1920x1080 -latitude 18 -longitude -70 -starfreq 0
./scripts/xplanet.sh config --scene converted.scene.toml
```

Use an unused destination. The importer refuses to overwrite and may
refuse unsupported features or settings; keep the original intact. Check
the resulting scene and its relative resource paths with **Validate** and
**Preview** before selecting it for the desktop. If the scene cannot be
represented, recreate it in TOML or use the [archived 1.6.2 setup](https://github.com/blogabe/xplanet-legacy/releases/tag/v1.6.2).

See [importer limits and diagnostics](https://github.com/blogabe/xplanet-renderer/blob/main/docs/scene-files.md).
