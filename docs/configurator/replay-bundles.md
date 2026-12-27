# Package a replay for offline use

An offline replay bundle is an ordinary directory with the authored scene,
its explicitly listed inputs, and a TOML manifest with the size and SHA-256
of every file. Project-relative paths and original bytes are preserved. The
bundle does not include the renderer, rendered frames, or the desktop
configuration.

From the Xplanet checkout on macOS or Linux, with Python 3.11 or newer:

```sh
PYTHONPATH=scripts python3 -m configurator.replay_bundle pack \
  --root /path/to/project \
  --scene config/eclipse.scene.toml \
  --asset maps/day.png --asset maps/night.png \
  --output /path/to/new/eclipse-replay
PYTHONPATH=scripts python3 -m configurator.replay_bundle verify /path/to/new/eclipse-replay
```

For this legacy schema 1 format, list every direct asset, including optional
marker files if the scene names them. Check nested references yourself: for example, if an archived marker
uses a custom icon or font, list that file as another `--asset`. Legacy schema 1 replay packaging and verification refuse authored
satellite selectors. Even explicitly listing the selector and companion
files does not bind nested inputs. Use native certification below. The packer does not
chase links in marker files, find missing inputs in an installed share
directory, or fetch from the network. Only package scenes and assets you
trust, and review any nested references for absolute or machine-local paths.

Replay is not a historical feed downloader. Snapshot active clouds and
TotalMarker outputs into dated archive paths and refer to those copies in the
scene. Known live paths, symlinks, non-regular files, paths outside the project,
and existing output directories are refused. Verification reports unexpected
or missing files and edits; a matching manifest establishes integrity, not
who authored the files or how accurate the historical assets are.

Copy the bundle directory to the offline machine. Use a compatible installed
renderer (with CSPICE only if the scene needs SPICE). For an exact preview,
set the project root to the bundle and supply the target frame and replay
start in UTC. A renderer with replay cue support reads embedded chapter and
camera entries from the unchanged scene.

```sh
xplanet2 --scene /path/to/eclipse-replay/config/eclipse.scene.toml \
  --project-root /path/to/eclipse-replay \
  --replay-frame 2024-04-08T18:15:00Z 2024-04-08T18:00:00Z \
  --output - > eclipse-frame.png
```

## Native dependency-certified replay (schema 2)

Choose a compatible renderer that advertises `dependencies.native.v1`.
The authored TOML and assets retain their exact bytes and project-relative
paths; the manifest adds renderer provenance and a checksummed machine
native dependency report. Explicit `--asset` choices must be exactly the
present project assets resolved by that renderer, including selected orbital
catalogs and nested marker icons/fonts. Optional absent files are recorded,
not created. Installed prerequisites are bound by role, relative name, size,
and content hash and must be present in the selected renderer installation;
they are not copied as project assets. Ordinary contained symbolic links are
materialized as regular files at their logical paths after verification.
Unknown roles, escaping or managed aliases, known live-producer paths,
omitted or extra assets, and changed inputs refuse with the named paths.
Archive mutable source products to dated paths first. This is a static offline
snapshot, never an approval for continuously changing desktop assets.

```sh
PYTHONPATH=scripts python3 -m configurator.replay_bundle pack \
  --root /path/to/project --scene config/replay.scene.toml \
  --asset archives/orbits.txt --asset archives/orbits.txt.omm.csv \
  --asset images/satellite.png --renderer /absolute/path/to/xplanet2 \
  --output /path/to/replay
PYTHONPATH=scripts python3 -m configurator.replay_bundle verify /path/to/replay \
  --renderer /absolute/path/to/xplanet2
PYTHONPATH=scripts python3 -m configurator.replay_bundle render /path/to/replay \
  --renderer /absolute/path/to/xplanet2 --output /path/to/frame.png \
  --start 2024-04-08T18:00:00Z --frame 2024-04-08T18:15:00Z
PYTHONPATH=scripts python3 -m configurator.replay_bundle render-sequence /path/to/replay \
  --renderer /absolute/path/to/xplanet2 --output /path/to/new/frames \
  --start 2024-04-08T18:00:00Z --end 2024-04-08T18:15:00Z --step 60
```

The native render commands require schema 2. They copy the verified bundle
into a private temporary snapshot, validate the selected executable's actual
capabilities and identity, and compare the native dependency report before and
after each frame. New PNGs or a complete sequence with `index.tsv` are published
only after the checks succeed, with no overwrite; on refusal, temporary output
is removed. The sequence limit is 10,000 frames, 512 MiB of PNGs, and a
20-minute rendering budget. This intentionally uses individually checked frames,
not the ordinary warm sequence exporter.

The existing asset bounds remain 64 distinct files, 128 MiB per file, and
512 MiB total. Classic native-bound JPL DE200/405/406 files (`.200`, `.405`,
`.406`, or `.bin`) may be included only after native header validation and
within these sizes. A 53 MiB DE405 can fit a native replay directory; it cannot
fit the smaller 20 MiB scene pack. Larger DE406 files exceed the replay limit.
An active Rayleigh recipe needs at least 273 mandatory tables plus the recipe
itself; even the smallest valid set exceeds both formats' asset-count budgets.
Rayleigh is local-only, not an automatically copied portable dependency. No data is
fetched or licensed for redistribution by this command.
