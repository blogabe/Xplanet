# Xplanet 2 Configurator

From a complete checkout, run `./scripts/xplanet.sh config` in an
interactive terminal. Configurator runs in an isolated environment with
Python 3.11 or later. If asked, let it prepare that environment; this
downloads the pinned Textual packages from PyPI. For explicit preparation:

```zsh
./scripts/xplanet.sh config --prepare
```

If preparation failed or the dependency lock changed, move only the old
`.state/configurator/venv` directory aside to an unused name, then prepare
again. Leave your scene files and any old private drafts in place. Help and
`config --guide` do not require the private environment.

Use **Browse scenes** for the shipped gallery or **Saved scenes** for TOML
scenes saved in the checkout's `config/` directory. **Camera & time**
covers common camera settings; the TOML draft exposes the other settings.
Use **Validate** (F6) and **Preview** (F5) before saving. **Save copy**
writes a new file beside the original and never overwrites one. Use
Ctrl-Q to leave; review the confirmation if the draft has unsaved edits.

Open a scene directly when it lives outside the picker:

```zsh
./scripts/xplanet.sh config --scene config/my-earth.scene.toml --project-root "$PWD"
```

Use `--project-root` when the scene uses checkout-relative assets. Use
`--renderer /absolute/path/to/xplanet2` to preview with a separate build.
For a legacy `.conf`, [import once](import.md) and open the resulting
TOML. The current editor does not run native 1.x scenes.

**Review desktop Apply** reviews a saved TOML against the launcher's
configured renderer and selects it for the next supported desktop start
or restart. It does not restart a running desktop. The
[editing and selection guide](declarative-scenes.md) explains the clock,
preview limits, stale review, and custom-scene recovery.

Use **Replay** to preview or export a sequence at explicit UTC times.
It does not download historical data. See the [eclipse example](eclipse-replay.md)
and [offline bundle guide](replay-bundles.md).
