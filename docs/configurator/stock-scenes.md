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

## Planetary stock scenes for Xplanet 2

Open **Planetary stock scenes…** next to **Gallery recipes…** in the studio.
Choose a body, then **Preview**. Open the PNG in the system viewer on macOS
or use the displayed path while the browser is open. This visual gallery is
read-only and leaves your current draft, selection and desktop unchanged.

| Body | What the stock scene shows |
| --- | --- |
| Moon | Apollo and other landing sites; selected craters and maria. |
| Mars | Mission touchdown sites, Olympus Mons, Valles Marineris, Gale and Jezero. |
| Titan | The Huygens touchdown on the bundled Titan map. |
| Venus | Approximate Venera 13 and 14 touchdowns on the bundled surface map. |

Each preview is a 1920×960 flat global map, using the checkout's existing
texture and the same [static planetary marker layers](../planetary-markers.md)
available for authored scenes. The previews fill the night side to keep
the markers visible. They show neither current rover positions nor how
the surface or sky looked at landing time.

Use a v2 renderer with FreeType text (and JPEG for Venus). The gallery
uses the selected renderer's installed `share/xplanet/fonts/FreeMonoBold.ttf`,
or a regular `fonts/FreeMonoBold.ttf` in the checkout when using an
unpackaged binary. If neither is present, supply the font from your own
authorized local resources or choose an installed v2 renderer with the
font. The gallery does not download or install anything. It stages only
the selected example's assets for rendering and discards that staging
copy afterward; the PNG stays private until the gallery closes.

To edit or reuse a template, use the [authored scene editor](declarative-scenes.md)
with the checkout's asset root. Unlike the gallery, the editor's direct
preview expects its font in the project; use a locally available font
you have the right to use. From the launcher checkout:

```sh
./scripts/xplanet.sh config --scene scripts/configurator/samples/scenes/moon-mission-sites.scene.toml \
  --project-root "$PWD" --renderer /absolute/path/to/xplanet2
```

## Optional installed sky examples

The package's Bright Stars and Constellations templates require your own authorized star catalogue and (for Constellations) sky-arc data. They are not part of the planetary gallery above. See the installed \`share/xplanet/config/README.md\` for copying a template into your project.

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
