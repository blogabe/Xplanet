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

List every direct asset, including optional marker files if the scene names
them. Check nested references yourself: for example, if an archived marker
uses a custom icon or font, list that file as another `--asset`. If the
scene loads a satellite selector, also list the adjacent orbit companion,
for example `--asset satellites/stations.tle` for the selector
`satellites/stations` (or its `.omm.csv` companion). The packer does not
infer these files. A bundle can verify with a missing companion, but the
renderer will warn and skip those satellites. The packer does not chase
links in marker files, find missing inputs in an installed share directory,
or fetch from the network. Only package scenes and assets you trust, and
review any nested references for absolute or machine-local paths.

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
