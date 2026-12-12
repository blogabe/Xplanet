# Offline Santa replay

Follow an original, fictional route around the world during **December 24,
2026 at 10:00 UTC through December 25 at 10:00 UTC**. The start is inclusive
and the end is exclusive. The route begins when Christmas Day starts in
UTC+14, so every viewer sees the same position at the same instant. The
map labels the moving marker **Santa (replay)** and shows only the trail
already traveled. No network or live tracking data is involved.

From a portable macOS or Linux installation, with Python 3.11+ available:

```sh
./bin/xp santa --output-dir "$HOME/Santa-Replay" --watch
```

In a Git checkout, use `./scripts/xplanet.sh` instead of `./bin/xp`.
The command prefers the bundled renderer, then `xplanet2` on PATH. Keep the renderer’s stock
font in its installed share directory. Use
`--renderer /absolute/path/to/xplanet2` if needed. The replay uses the
same renderer 2.2.2 already provides; no new renderer is required.

Choose a new output directory whose parent exists. The command waits if
started before the window, then writes `santa-replay.png` and replaces it
about once per minute while running. Open that file in a viewer and reload
it to see updates. When the window closes, or you stop the foreground
command with Ctrl+C, it removes the replay PNG and leaves the directory.
For one still during the window, omit `--watch`; the still is kept.
An inactive one-shot call writes nothing. After the window, even
`--watch` exits without writing anything.

There is no wallpaper change, background job, date override, or change
to your selected scene. This replay uses its own scene, marker, and arc
files, and leaves your existing TotalMarker setup alone.

Windows archives also include the replay inputs and script. The direct
script can be tried from PowerShell with Python 3.11+ and the packaged
renderer, without installing `xp` or enabling wallpaper integration:

```powershell
py -3 .\scripts\totalmarker\santa_replay.py --output-dir "$HOME\Santa-Replay" --watch
```

The fixed route in [route.toml](../config/replays/santa-2026/route.toml) was
authored for Xplanet and is not a copy of a public tracker. It is used
to generate ordinary renderer marker and arc files.
