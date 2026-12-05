# Xplanet 2 configuration

On a new v2 setup, `config/xplanet.toml` describes the scene,
`config/earth` stores personal map markers, and
`config/totalmarker.toml` configures the source jobs. Their examples
ship with the repository. Setup does not need a `launcher.toml`.

Copy [launcher.example.toml](../config/launcher.example.toml) to
`config/launcher.toml` only to override a default. For example, to rotate
the included monthly Earth maps, use:

```toml
schema_version = 1

[maps]
monthly_set = "world.topo"
```

Point `maps.day` in `config/xplanet.toml` at `images/earth.png`. Paths in
launcher scenes resolve from the checkout root. `xplanet.sh earth`
updates that same link when invoked manually or by the monthly job. A scene
that points directly to a named map file keeps that texture regardless of
what the monthly job does. Set `[desktop] live = false` to freeze the
wallpaper at the scene's UTC time.

To migrate a legacy `.conf`, use the renderer's explicit
`--import-legacy` command from a staged copy with the old assets. Review
anything that the importer cannot carry over. Copy the resulting TOML scene
to `config/xplanet.toml` without moving its assets; use the same checkout
root as its asset base. V2 does not discover or source `xp.def` and does
not take `.conf` as launcher runtime configuration.
