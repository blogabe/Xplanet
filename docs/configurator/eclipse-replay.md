# Replaying the April 8, 2024 eclipse

Open a TOML scene and choose **Replay**. Seek to a frame, then choose
**Add chapter or camera keyframe**. Enter a label, a latitude and longitude,
or both. The cue is added to the document draft. It is not written to the
original file or applied to the desktop. Use **Jump to chapter** to preview
its exact UTC time within the chosen range, even between two samples. Close Replay and use
**Save copy** to write a new scene.

Cues are ordinary TOML:

```toml
[[replay.chapters]]
utc = "2024-04-08T18:17:18Z"
label = "Greatest eclipse"

[[replay.camera]]
utc = "2024-04-08T18:17:18Z"
latitude_deg = 25.2867
longitude_deg = -104.1383
```

Within each list, the UTC times must be strictly increasing. A later camera
cue changes the framing between the two times. Camera cues require a
body-fixed viewpoint. Use the TOML editor to change or remove a cue.
Preview and export require a renderer that supports replay cues.

This fixture uses deliberately plain synthetic Earth textures and the
built-in Sun/Moon model, with no downloaded kernels or live feeds. It is a
workflow check, not an observation or an independent prediction of
contact times. The greatest-eclipse chapter is rounded to a whole second
from the [NASA GSFC path table](https://eclipse.gsfc.nasa.gov/SEpath/SEpath2001/SE2024Apr08Tpath.html);
other cues follow known test instants from the
[renderer eclipse qualification](https://github.com/blogabe/xplanet-renderer/blob/main/docs/eclipse-2024.md).

Generate the fixture, pack it, and verify the result from the Xplanet
checkout root. Both destination directories must be new:

```sh
PYTHONPATH=scripts python3 -m configurator.eclipse_fixture eclipse-project
PYTHONPATH=scripts python3 -m configurator.replay_bundle pack \
  --root eclipse-project --scene config/eclipse.scene.toml \
  --asset maps/day.png --asset maps/night.png --output eclipse-bundle
PYTHONPATH=scripts python3 -m configurator.replay_bundle verify eclipse-bundle
```

In the Configurator, set the UTC range and interval, choose **Export
sequence**, and enter a new absolute output folder. Export uses the current
draft and preserves authored transparency. It does not save the scene or
change the desktop. Cancel with Ctrl-C; completed PNGs may remain, and a
complete sequence has `index.tsv`.

The bundle is a project root. Export one frame per minute without
consulting live data:

```sh
xplanet2 --timeline 2024-04-08T15:40:00Z 2024-04-08T21:20:00Z 60 \
  --output-dir eclipse-frames -- --scene eclipse-bundle/config/eclipse.scene.toml \
  --project-root eclipse-bundle
```
