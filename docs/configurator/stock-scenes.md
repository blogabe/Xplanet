# Stock scenes

Open **Stock scenes…** in the [studio](reference.md), then preview and save a
new named copy. The 24 native pairs under `scripts/configurator/samples/scenes`
are read-only starting points, separate from `config/scenes`. Opening never
adopts their illustrative executable or asset-root paths. The local renderer and
checkout supply previews; no provider refresh or desktop operation occurs.

All start at **1920×1080**, with other bounded dimensions available. Fixed-time
examples use 2000-01-01 12:00 UTC, except the orbital Earthrise scene at
2000-01-18 12:00 UTC; Now scenes sample each preview's renderer clock.
Maps are bundled/installed imagery, not historical photographs at that instant.

| Group | Scenes | Purpose |
| --- | --- | --- |
| Lunar orbital limb | `earthrise-lunar-orbit` | Fixed lunar orbital camera with a small crescent Earth and Sun; no surface/event claim. |
| Earth | `earth-solar-dawn`, `earth-september`, `earth-from-moon` | Solar-hour framing, dated seasonal imagery, body-origin view. |
| Single bodies | `moon-from-earth`, `jupiter-cloudtops`, `saturn-rings` | Phase, cloud texture, inclined ring framing. |
| Mars from moons | `mars-from-phobos`, `mars-from-deimos` | Same 80° FOV to compare near/far apparent size. |
| Jupiter from moons | `jupiter-from-io`, `jupiter-from-europa` | Same 45° FOV; no moon surface or terrain. |
| Saturn from moons | `saturn-from-titan`, `saturn-from-iapetus` | 25° and 12° FOV artistic framing; compare ring orientation. No Titan atmosphere simulation. |
| Other relationships | `europa-from-jupiter`, `uranus-from-miranda`, `pluto-from-charon` | Reverse relationship, Uranian viewpoint, close binary. |
| Enlarged systems | `jupiter-inner-enlarged`, `saturn-inner-enlarged`, `pluto-charon-system` | Explicit illustrative shared scale. |
| Selective enlargement | `jupiter-europa-enlarged`, `saturn-titan-enlarged` | One moon enlarged; others inherit the stated scale. |
| Orbit guides | `jupiter-orbit-guides`, `saturn-orbit-guides`, `pluto-charon-guides` | Sampled parent-relative guides, not spacecraft tracks or predicted events. |

`earth-solar-dawn` uses an orthographic view at solar hour 6 and a geographic
grid. `earth-september` pairs the September 2004 map with Earthlights 2002.
The [authored v2 September scene](../../scripts/configurator/samples/scenes/earth-september.scene.toml)
uses that specific map, not the rotating map link. To render it from the
checkout root with the packaged v2 renderer:

```sh
xplanet2 --scene scripts/configurator/samples/scenes/earth-september.scene.toml \
  --project-root . --output september.png
```

`earth-from-moon` uses FOV framing. The Moon phase, Jupiter cloudtops and Saturn
ring examples use a 15% shadow brightness; Saturn's observer latitude is 25°.

## Interpretation and limits

Ordinary body-origin cameras use the origin body's **centre**. `earth-from-moon`
retains that behavior. The separate [lunar orbital camera](orbital-camera.md)
supports `earthrise-lunar-orbit`: an offset spherical lunar observer, static
Moon texture, small crescent Earth and Sun. It was verified in a finite 1920×1080
render. It is not a Moon-surface, terrain or Apollo reconstruction.

FOV/radius and body magnification are framing controls, not a certified optical
camera or astronomical measurement. Incidental bodies may appear; the engine
has no general per-body Hide feature. Dates remain subject to the studio's
conservative backend policy, including active Pluto/Charon before 2100.

Finite tests rendered the original 23 stock scenes at 1920×1080 with the
available Xplanet 1.3.1 build, plus a separate check for the orbital Earthrise
scene. This does not certify other builds, texture orientation or future dates.
See [resource availability](../resources.md) for the Uranus texture gap.
Use [configuration health and resource diagnostics](diagnostics.md)
to distinguish missing resources, explicit build limitations and unknowns.
