# Install the complete Xplanet archive

Use an **Xplanet** release archive for the launcher, renderer, maps,
Configurator, TotalMarker, examples, and documentation in one download.
A renderer-only archive or GitHub's auto-generated source ZIP is not an
Xplanet install. Download the archive for your OS and CPU and verify its
SHA-256 against the release's checksum list before extracting. Extract
to a new directory that you own. Do not extract over a working install.

The archive includes all 12 months of each Earth map family (`world`,
`world.topo`, `world.topo.bathy`), lights, bump, and specular textures,
and planetary maps. The renderer's smaller stock data is separate under
`share/xplanet/`. See [map credits and terms](asset-credits.md). Supply
SPICE kernels and any credentials needed by your chosen live providers
separately; no kernels or account information are bundled.

## macOS and Linux

On macOS, move the extracted folder out of Downloads before running setup
or starting the managed desktop. Use a folder you own in your home directory,
for example `~/Xplanet`. A foreground preview can work from Downloads even
when macOS denies the background job access there.

From the extracted folder, use the launcher and renderer that came together:

```sh
./bin/xp render
./bin/xp setup --defaults
```

The first command renders the stock scene without Python. Setup needs a
Python 3.11+ interpreter on PATH (for example, from uv); it prepares
missing files without registering jobs or fetching live feeds. The
launcher needs zsh (`/bin/zsh`). No Homebrew is needed for a portable
archive. If macOS blocks a downloaded executable, see
[desktop troubleshooting](management.md#troubleshooting). Do not run
Homebrew `install` or Git `update` in an extracted archive; install a
new verified archive alongside it and migrate your personal configuration.

### Choose stock or seasonal Earth

After setup, edit `config/launcher.toml`: set `[desktop].scene` to
`"config/xplanet.toml"` and set `[maps].monthly_set` to one of the three
map families. Under `[maps]` in `config/xplanet.toml`, replace
`solid_rgb` with `day = "images/earth.png"`. Keep the supplied root-level
`palette = "share/xplanet/rgb.txt"` when using named colors. Then run:

```sh
./bin/xp setup --defaults
./bin/xp render
```

### Offline Santa replay

To render the opt-in seasonal replay with the bundled renderer, see
[Santa replay](santa-replay.md). The foreground command writes a separate
image. You can also [enable it on your existing desktop](santa-replay.md#on-the-normal-desktop)
without registering a job.

### Show and refresh live markers

Review `config/totalmarker.toml`, then run a chosen refresh, for example
`./bin/xp quake`. Under `[layers]` in the scene, add
`optional_markers = ["markers/quake"]` (or add that path to the existing
list). Refreshing data does not add it to a scene by itself. See
[TotalMarker setup](totalmarker-standalone.md) and the
[Configurator guide](configurator/user-guide.md) for optional feeds and
scene editing. To prepare the isolated Configurator dependencies, run
`./bin/xp config --prepare`, then `./bin/xp config`.

On macOS, the interactive `./bin/xp setup` offers job registration,
which may start the desktop. Don't register test jobs over a working
install. On Intel Sequoia 15.8.3, the exact 2.2.2 archive passed a
quarantined Safari download, setup without Homebrew, a desktop render,
an automatic refresh and wallpaper restoration. See the
[qualification record](release-verification.md#published-222). On Linux, the
[Plasma Wayland foreground route](../presenters/linux/PLASMA-WAYLAND.md#opt-in-foreground-trial)
is single-display and opt-in. It does not install a login job. Use the
archive's `bin/xp` and `bin/xplanet2` in the documented command.

## Windows

Use PowerShell in the extracted folder. The native renderer and stock
scene do not require Git, zsh, Homebrew, or Python:

```powershell
.\xplanet2.exe --version
.\xplanet2.exe --scene .\config\xplanet.toml --project-root . --output .\earth.png
```

For a seasonal render, make a copy of the supplied scene and point
`[maps].day` directly at a bundled monthly PNG (use forward slashes in
TOML). Replace `solid_rgb` rather than setting both. Windows does not
run the zsh launcher, register wallpaper jobs, or create the monthly
links automatically. Bundling the launcher source and Python tools
does not in itself qualify those tools on native Windows.

## Maintainers

[Release verification](release-verification.md) covers archive assembly,
map completeness, and exact-package acceptance on physical or guest OSes.
