# Xplanet

Render Earth, planets and moons, explore scenes in the Configurator, or keep a
live Earth view on your desktop. This repository provides the launcher, maps,
Configurator and TotalMarker overlays. The [Rust renderer](https://github.com/blogabe/xplanet-renderer)
is a separate project and installs as `xplanet2`.

## Platform support

| Platform | Installation and desktop support |
| --- | --- |
| macOS | Apple silicon, macOS Sequoia (15) or later. Homebrew builds the renderer and macOS presenter. The launcher manages the live desktop and optional refresh jobs. |
| Linux | Standalone renderer archives for x64 (glibc 2.34+) and ARM64 (glibc 2.35+). KDE Plasma Wayland has an [opt-in foreground wallpaper mode](presenters/linux/PLASMA-WAYLAND.md#opt-in-foreground-trial) for one display; it does not install a login service. |
| Windows | Unsigned standalone x64 and ARM64 renderer ZIPs. No managed wallpaper. |

For the full portable install, use a named archive from
[Xplanet releases](https://github.com/blogabe/Xplanet/releases) when available.
It includes the renderer, launcher, map collection and tools together. See the
[portable install guide](docs/portable-install.md) for the archive layout,
seasonal Earth and platform-specific setup. Older renderer-only downloads
and their checksums are in the
[renderer releases](https://github.com/blogabe/xplanet-renderer/releases).
Xplanet 2 ships TOML setup examples. For an older installation, see the
[v2 migration guide](docs/launcher-config-migration.md) or the separate
[legacy 1.6.2 release](https://github.com/blogabe/xplanet-legacy/releases/tag/v1.6.2).

## Install on macOS

You need [Homebrew](https://brew.sh/) with `trust --formula` support, plus Git,
curl and zsh. Allow several gigabytes for maps, Git history and private runtimes.
See [checkout size](docs/management.md#checkout-size) for the shallow-clone option.

```sh
/bin/zsh -c 's=$(curl -fsSL https://raw.githubusercontent.com/blogabe/Xplanet/main/scripts/xplanet.sh) && eval "$s"' -- bootstrap
```

Bootstrap runs the current GitHub `main` script and clones into a new
`~/.xplanet`. If that directory already exists, use the commands in your
existing checkout instead. Starting with 2.2.1, the only current formula is
`xplanet2`, with CSPICE built in. Supply your own JPL SPICE kernels when a
scene needs them. If you installed `xplanet2-cspice` with 2.2.0, follow the
[one-time switch](docs/management.md#switch-homebrew-variants); bootstrap
and update do not remove or replace its keg.

For a fresh install without setup prompts or desktop changes, clone into a
new directory and use `./scripts/xplanet.sh install --defaults` from that
checkout.
This prepares missing files without fetching live feeds, registering jobs or
starting the desktop. Use `./scripts/xplanet.sh setup` to review automation or
`./scripts/xplanet.sh start` to start the desktop. The stock scene does not
display managed live feeds. See [setup and build choices](docs/management.md).

## Update an existing installation

From your checkout, run:

```zsh
./scripts/xplanet.sh update
```

This checks the configured Git upstream and the Homebrew tap. It only
fast-forwards, keeps your installed formula and rebuilds it only if its
recipe changed. It does not rerun setup. After a successful rebuild it
attempts a validated restart only if Xplanet was already running.

If a reviewed Configurator scene is selected, the launcher may refuse a
renderer upgrade rather than invalidate that selection. Follow its
instructions to return to your custom configuration, update, then review
and select the scene again. See [renderer updates and restart preflight](docs/management.md#restart-preflight-and-renderer-updates).

## Scenes and desktop

Run `./scripts/xplanet.sh config` to browse, edit and preview TOML scenes.
The Configurator and TotalMarker require Python 3.11+; the Configurator
uses an isolated UI runtime. Preview and Save Copy leave the desktop
alone. Review and select a saved scene to use it at the next desktop
start or restart. See the [Configurator guide](docs/configurator/user-guide.md).

Replay scenes at exact UTC times, keyframe camera changes and export numbered
PNG frames. Start with the [April 2024 eclipse replay](docs/configurator/eclipse-replay.md),
follow Voyager 1 from launch to the heliopause in the
[offline mission atlas](docs/configurator/declarative-scenes.md), or use
[checksummed replay bundles](docs/configurator/replay-bundles.md) to take
your own scenes and assets offline. Replay does not download historical data.

The stock scene uses the renderer package's Earth texture. To use this
checkout's monthly Earth maps, set `day = "images/earth.png"` in your authored
scene's `[maps]` table (replace `solid_rgb` if present). Set the following in
`config/launcher.toml`:

```toml
[maps]
monthly_set = "world.topo"
```

Run `./scripts/xplanet.sh earth` to update the map link. See the
[v2 configuration guide](docs/launcher-config-migration.md) for scene selection
and centered fit on macOS. For native 8K in the authored TOML editor or
in renderer file exports, set the scene's output to 7680 × 4320. Marker text
inherits the label font and size unless the marker row overrides them;
icons and symbols are unaffected.

On macOS, `start`, `stop` and `restart` control the managed desktop.
The presenter leaves the system wallpaper in place underneath. A managed
v2 restart waits for replacement frames before stopping the old display.
See [desktop commands](docs/management.md#desktop-commands) for behavior
and limitations. Run `./scripts/xplanet.sh --help` for the full command list.

## Live data and troubleshooting

TotalMarker fetches clouds and generates earthquake, storm and volcano
overlays. NORAD satellites and central solar-eclipse overlays are opt-in.
[Aurora](docs/management.md#aurora) can add NOAA's forecast glow to the
night map. Configure sources and styles in
[`config/totalmarker.toml`](config/totalmarker.example.toml), then add the
products you want to your scene. Cloud refreshes need your own source URL
and any credentials it requires. For data without desktop setup, see
[standalone TotalMarker](docs/totalmarker-standalone.md).

Use `./scripts/xplanet.sh health` for saved status or `health --live` to
check providers without updating your overlays. A failed refresh does not
make data fresh: verified output can be retained until its product-specific
expiry. A fresh install has nothing to display for that source until a
refresh succeeds. See [data freshness and recovery](docs/technical-notes.md#failure-and-recovery).

If a scene previews correctly but the wallpaper does not appear, check
[desktop troubleshooting](docs/management.md#troubleshooting). Previewing
does not verify desktop permissions. For missing maps, fonts or optional
layers, see [resources and prerequisites](docs/resources.md).

## Documentation and credits

See the [documentation index](docs/README.md) for setup, scene authoring,
scheduling and maintenance. Homebrew formulas are maintained in the
[Xplanet tap](https://github.com/blogabe/homebrew-xplanet).

[Xplanet](https://xplanet.sourceforge.net/) is by Hari Nair. Michael Dear's
original Perl TotalMarker inspired this Python version. Original project
code and documentation are [GPL-2.0-or-later](LICENSE-NOTICE.md). Bundled
assets, third-party data and upstream software retain their own terms;
see [asset credits and source records](docs/asset-credits.md).
