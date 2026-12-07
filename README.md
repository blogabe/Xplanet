# Xplanet for macOS

[Xplanet](https://xplanet.sourceforge.net/) renders Earth, other planets and moons.
This project brings its maps, scene configuration, current-data overlays and
macOS desktop automation together. Xplanet is required for previews and the desktop.

Use the [Rust renderer](https://github.com/blogabe/xplanet-renderer) for
XP2. The [legacy 1.6.2 renderer](https://github.com/blogabe/xplanet-legacy/releases/tag/v1.6.2)
remains available separately.

The [configurator](docs/configurator/user-guide.md) lets you explore and preview
scenes, save native configurations and explicitly select a scene for the next
start/restart. See the [stock scenes](docs/configurator/stock-scenes.md).

TotalMarker downloads cloud imagery and generates earthquake, volcano and storm
markers, storm tracks and update labels. Optional NORAD satellite and central
eclipse products are disabled by default.
[Aurora](docs/management.md#aurora) adds a NOAA forecast glow to the night map
on new guided setups and can run independently on Linux.

`xplanet.sh` manages installation, setup, updates and desktop control; optional
launchd jobs start the display and schedule refreshes. Both the configurator and
TotalMarker require Python 3.11+. The configurator's UI dependencies are isolated;
TotalMarker's standalone overlays use only the Python standard library.

[Xplanet](https://xplanet.sourceforge.net/) is by Hari Nair. Michael Dear wrote
and maintained the original Perl TotalMarker, which inspired this Python version;
see [credits and third-party terms](docs/asset-credits.md).

See the [documentation index](docs/README.md) and [TotalMarker configuration template](config/totalmarker.example.toml).

## Install on macOS

The default Xplanet 2 Homebrew installation is supported on Apple silicon
with macOS Sequoia (15) or later. Homebrew builds the renderer and its
matching desktop presenter from source. The standalone presenter has a
lower build target; that is not the minimum for the managed package.
See [older macOS or legacy installs](docs/management.md#fileless-desktop).

Requires [Homebrew](https://brew.sh/) with `trust --formula` support, Git, curl and zsh.
The bundled maps are large; allow several gigabytes for the checkout, history and
private runtimes. A shallow manual clone is available; see [installation details](docs/management.md#checkout-size).

```sh
/bin/zsh -c 's=$(curl -fsSL https://raw.githubusercontent.com/blogabe/Xplanet/main/scripts/xplanet.sh) && eval "$s"' -- bootstrap
```

The one-liner executes the current GitHub `main` scripts; review them before
running if you need to verify that version. Bootstrap keeps an installed
`xplanet2-cspice` build rather than installing the standard formula over it.
To choose CSPICE explicitly, append `--homebrew-v2-cspice` after `bootstrap`.
At Step 1, restore personal files
into `~/.xplanet/config/` before answering yes, or continue without copying
anything for a fresh setup. Set your cloud URL in
`~/.xplanet/config/totalmarker.toml` before enabling cloud refreshes.

Or clone into a new directory and run setup through the installer:

```sh
git clone https://github.com/blogabe/Xplanet.git ~/.xplanet
cd ~/.xplanet
./scripts/xplanet.sh install --defaults
```

Use a destination that does not already exist; open an existing checkout in place.
On a fresh checkout, `./scripts/xplanet.sh install --defaults` selects Xplanet 2.
Use `./scripts/xplanet.sh install --homebrew-v2-cspice --defaults` instead if
you want to use JPL SPICE kernels. The two formulas are alternatives and
both install `xplanet2`. Existing 1.6.2 setups stay on 1.6.2 until you
[migrate their configuration](docs/launcher-config-migration.md).
See [install and upgrade](docs/management.md#homebrew-install-and-upgrade).
On Xplanet 2, `--defaults` installs and prepares missing files without prompts.
It does not fetch live feeds, register jobs or start the desktop. When ready,
run `./scripts/xplanet.sh start`, or run `./scripts/xplanet.sh setup` to review
automation. Guided setup for the stock scene offers only desktop startup at
login, since the stock scene displays no managed live feeds.
The live desktop needs a compatible Xplanet package. It does not replace your
system wallpaper, so stopping it reveals your original one. See
[desktop setup](docs/management.md#fileless-desktop).

For TotalMarker-only use, including Linux, see
[Running TotalMarker independently](docs/totalmarker-standalone.md).

## Maps and configuration

Resources come from different places: the installed Xplanet package supplies its
stock data, this checkout supplies additional textures, and TotalMarker generates
current-data overlays. A compiled feature, an available file and a configured
scene are separate requirements. See [resources and prerequisites](docs/resources.md)
for lookup rules, optional data and the limits of packaged examples.

The default Xplanet 2 scene uses the Earth texture from the installed
package. To use the checkout's monthly `world.topo` imagery, select an authored
scene first; the installed stock scene cannot use project map links.

1. Copy `config/xplanet.example.toml` to `config/xplanet.toml` if you don't
   have a scene yet. In its existing `[maps]` section replace the
   `solid_rgb` line with `day = "images/earth.png"`.
2. In `config/launcher.toml`, set `scene = "config/xplanet.toml"` in
   `[desktop]`. Keep `live = true` and add the following section:

   ```toml
   [maps]
   monthly_set = "world.topo"
   ```

3. Run `./scripts/xplanet.sh earth` to update the link, then
   `./scripts/xplanet.sh restart` to show the scene. In guided setup, the
   optional automation group includes the monthly job when this set is
   configured.

See [Xplanet 2 configuration](docs/launcher-config-migration.md) for other
examples and legacy settings.

See [asset credits and source records](docs/asset-credits.md) for map provenance
and third-party terms.

TotalMarker settings live in `config/totalmarker.toml`. `[cloud]` selects a Xeric
or custom HTTPS image source and its credentials; `[quake]` selects a USGS feed
and magnitude threshold; `[storm]` uses NHC and JTWC; `[volcano]` supports CAP or
Smithsonian GVP weekly data. See `config/totalmarker.example.toml` for styles,
intervals and output settings. If a launchd job needs a credential from the
environment, configure it for that job; launchd does not inherit your interactive
shell environment.

## Commands

Run `./scripts/xplanet.sh --help` for the current command list. Commands work from
any directory. Bare `./scripts/xplanet.sh` opens [terminal management](docs/management.md);
`config` opens the Xplanet 2 scene editor: reopen a TOML scene, preview,
save a new copy or cancel; explicitly select a reviewed scene separately from restart. See [Configurator](docs/configurator/README.md)
for its explicit isolated-runtime preparation and current limits. Management also offers
[TotalMarker interpreter selection](docs/python-runtime.md): Homebrew is recommended,
with uv-managed Python available as an explicit choice. Guided setup also offers
[optional zsh tab completion](docs/management.md#optional-zsh-tab-completion).

| Command | Action |
| --- | --- |
| `bootstrap` | Clone into a new `~/.xplanet`, then run install (Homebrew required) |
| `install` | Install Xplanet and Python, then run setup |
| `setup [--dry-run\|--check]` | Prepare or inspect this installation |
| `config [--prepare]` | Open the TOML editor; use `--legacy-1.6` for the old studio |
| `update` | Fast-forward Git, then reinstall Xplanet if the tap formula changed |
| `start` / `stop` / `restart` | Start, stop, or restart the desktop display |
| `cleanup [--dry-run]` | Preview or manually remove old Xplanet wallpaper cache files |
| `preview` / `render` | Render the custom Earth configuration under `output/preview/` |
| `earth` | Select the current seasonal Earth map |
| `clouds`, `quake`, `storm`, `volcano` | Refresh that product and its labels |
| `label` | Refresh update labels without fetching a product |
| `log-view [--file PATH]` | Read stderr with counts for repeated resize notices; raw logs stay unchanged |
| `log-trim [--dry-run] [--days N]` | Trim recognized event logs older than 30 days by default |
| `health [--live] [--json] [--verbose]` | Read saved health or validate sources; `health --wallpaper` reports cache sizes |
| `norad`, `eclipse` | Run an explicitly configured optional product |
| `aurora` | Refresh NOAA aurora; `--prepare` selects the night map offline, `--overlay-only` skips compositing |
| `diagnostics [--show]` | Explicitly probe renderer support, or show saved evidence |
| `test` | Run the supported macOS offline test suite |

`start` catches up the monthly map on the custom configuration path and runs one
launchd-owned foreground desktop, without automatic respawn after stop. A selected
studio scene keeps its reviewed map/time choices. `stop` removes the managed job
and stops current-user processes named `xplanet` or by the trusted configured
renderer, including finite renders; it does not discover arbitrary historical
renderer names. `restart` performs that stop before starting a display.
See [desktop behavior and upgrade details](docs/management.md#desktop-commands)
for geometry, previews, process names and the old-launcher transition.
If macOS wallpaper caches grow, see [manual wallpaper cleanup](docs/management.md#wallpaper-cache-cleanup).

To update your checkout:

```sh
./scripts/xplanet.sh update
```

`update` needs a configured upstream and fast-forwards only when local changes
allow it. It then updates Homebrew tap metadata and rebuilds the tap's Xplanet
formula from source only when its recipe differs from the installed build,
keeping the installed build options. If this user's Xplanet processes were running
before a successful reinstall, `update` requests a validated restart; otherwise it stays stopped. A changed renderer binding requires a fresh reviewed scene selection; failed preflight preserves the running display. If the
Homebrew check fails, the Git checkout may already be updated; rerun `update`
after resolving the reported issue.
It does not run setup.

## Output and freshness

Cloud labels show the image's embedded creation time, not the download time.
Missing or future creation metadata displays `UNKNOWN` in red. Quake, storm and
volcano labels show the latest successful refresh time; a failed refresh retains
the last good output and its earlier time. Label colors age from green through
yellow to red using the configured warning intervals.

Storm updates publish `markers/storm` and `arcs/storm` together. Incomplete or
stale source coverage does not replace the last good pair. See the command result
before treating any layer as current.

For timestamp, cache, and log details, see [Technical notes](docs/technical-notes.md).
For internal boundaries and file ownership, see [Architecture](docs/architecture.md).

Optional NORAD and eclipse products require deliberate configuration and
corresponding Xplanet display settings.

## Limitations and troubleshooting

Provider access and source coverage are separate; green labels alone do not prove
current access. Known limits include:

- Volcano reports through 2026-11-04 included rejected stale CAP coverage and HTTP
  403 from weekly HTML. A fresh install has no volcano markers until retrieval
  succeeds. New configurations try CAP first, with the Weekly Report HTML as
  fallback. See [volcano sources](docs/technical-notes.md#volcano-sources).
- Storm refreshes fail closed on incomplete coverage or unsupported provider-format
  changes, retaining the last-good marker/track pair.
- Six-digit NORAD catalog IDs require an Alpha-5 renderer. See [satellite setup](docs/management.md#show-the-iss).
- An intermittent missing-desktop-job restart was reported; later restarts were
  reported working, without a reproduced cause. See [troubleshooting](docs/management.md#troubleshooting).

Scene previews and reviewed selection do not verify desktop permissions or every
renderer build/asset. See [configuration health](docs/configurator/diagnostics.md),
[desktop troubleshooting](docs/management.md#troubleshooting), and the
[validation boundaries](docs/architecture.md#verification-boundaries).

## Sources

Data sources include
[USGS](https://earthquake.usgs.gov/earthquakes/feed/v1.0/geojson.php),
[NOAA/NHC](https://www.nhc.noaa.gov/),
[JTWC](https://www.metoc.navy.mil/jtwc/jtwc.html),
[Smithsonian GVP](https://volcano.si.edu/), [CelesTrak](https://celestrak.org/)
and [NASA GSFC eclipses](https://eclipse.gsfc.nasa.gov/). The Xplanet build is
provided through the [Homebrew tap](https://github.com/blogabe/homebrew-xplanet).

## License and credits

Original project code and documentation are [GPL-2.0-or-later](LICENSE-NOTICE.md).
Bundled textures, third-party data and upstream software retain their own terms; see
[asset credits and third-party terms](docs/asset-credits.md). Finished runtime
textures remain included; source tiles/archives are local development material.
