# Offline Santa replay

Replay the archived 2019 Santa itinerary during **December 24,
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

The foreground command does not change the wallpaper, start a background
job, override the date, or change your selected scene. This replay uses its own scene, marker, and arc
files, and leaves your existing TotalMarker setup alone.

Windows archives also include the replay inputs and script. The direct
script can be tried from PowerShell with Python 3.11+ and the packaged
renderer, without installing `xp` or enabling wallpaper integration:

```powershell
py -3 .\scripts\totalmarker\santa_replay.py --output-dir "$HOME\Santa-Replay" --watch
```

[route.toml](../config/replays/santa/route.toml) contains 420 stops from the
[Google Santa Tracker 2019 itinerary](https://firebasestorage.googleapis.com/v0/b/santa-api.appspot.com/o/route%2Fsanta_en.json?alt=media).
The original 25 hours are scaled to the 24-hour Xplanet window. Stop order,
coordinates, and relative arrival and departure timing are preserved,
including time spent at stops. The replay generates its own marker and
cyan, gold, pink, and green trail. It does not bundle tracker images,
branding, or live tracking.


## On the normal desktop

For the managed macOS desktop or the `xp desktop-plasma` loop, add this
to your existing `config/totalmarker.toml`:

```toml
[santa_replay]
enabled = true
```

It is off by default. Restart the existing desktop session after first
enabling it. The macOS feature uses the configured TotalMarker Python
3.11+ and the default one-shot transport. Fixed, reviewed, reactive,
and explicitly warm scenes keep their exact inputs. The regular Earth wallpaper shows the archived
offline replay only during the window above. It uses the existing redraw
interval, not a separate job. The head and traveled trail are generated
per frame from the same bundled route as the foreground preview. No
marker or arc files need to be added to the user's scene, and neither
the authored scene nor its settings are changed.
