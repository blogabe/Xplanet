# Bundled planetary markers

Xplanet 2 includes small, optional **Mission Sites** and **Landmarks**
overlays. They are files in [the planetary marker directory](../config/planetary-markers),
not TotalMarker feeds. Nothing is downloaded or scheduled, and no layer is
added to an existing scene. The examples use local files and work offline;
TotalMarker's provider inventory and Earth jobs are unchanged.

| Body | Mission Sites | Landmarks |
| --- | --- | --- |
| Moon | All six crewed Apollo landings, Surveyor 1, Luna 16/17, Chang'e 4, and Chandrayaan-3 | A selection of maria and craters |
| Mars | Viking 1/2, Pathfinder, Spirit, Opportunity, Phoenix, Curiosity, InSight, Perseverance, and Zhurong | Olympus Mons, Valles Marineris, Gale, and Jezero |
| Titan | Huygens | Not included |
| Venus | Approximate historical Venera 13 and 14 sites | Not included |

A rover's landing marker stays at its touchdown point even if the rover
moves. No impact sites are included or labeled as landings. The landmarks
are labels at representative centers, not feature boundaries. Luna 9 is
omitted because its location is uncertain. These educational coordinates
are not for navigation or image registration.

## Try a layer

In the Configurator, [Planetary stock scenes…](configurator/stock-scenes.md#planetary-stock-scenes-for-xplanet-2)
previews all four bodies with the maps already in Xplanet. These previews
are optional and do not change any active scene.


The supplied `preview.scene.toml` per body uses a plain surface so the
markers can be tested without a texture. Labels require an Xplanet 2 build
with FreeType and a font inside the scene directory. The example below uses
a locally installed `FreeMonoBold.ttf`; neither fonts nor textures are
added to the marker bundles. Choose a font you have the right to use.

From the launcher checkout, set `renderer` and `font` to your local paths:

```sh
renderer=/absolute/path/to/xplanet2
font=/absolute/path/to/installed/share/xplanet/fonts/FreeMonoBold.ttf
body=mars                          # moon, mars, titan or venus
scene_dir=$(mktemp -d)
cp -R "config/planetary-markers/$body/." "$scene_dir/"
mkdir "$scene_dir/fonts"
cp "$font" "$scene_dir/fonts/FreeMonoBold.ttf"
"$renderer" --validate --scene "$scene_dir/preview.scene.toml"
"$renderer" --scene "$scene_dir/preview.scene.toml" --output "$scene_dir/preview.png"
```

To use only one overlay, edit `[layers].markers` in the copied TOML and
keep the corresponding filename. To add an existing texture, copy it under
the scene directory and replace `[maps].solid_rgb` with e.g.
`day = "maps/mars.png"`. Check its geographic alignment before using
the results. To use a differently named font, copy it under the scene
directory and set `font="fonts/your-font.ttf"` on each marker line.
To work visually, open the copied TOML in the [Configurator's authored
scene editor](configurator/declarative-scenes.md). The renderer reads
the selected files only when that scene requests them.

This bundled overlay is separate from the Configurator's [installed
sky and planetary annotation import](configurator/installed-annotations.md).
That workflow can still snapshot a user's existing Moon, Mars, or sky
annotations without substituting these files.

## Coordinates, provenance and maintenance

[The versioned catalog](../config/planetary-markers/catalog.toml) retains
the original decimal values, directions, and per-record source citations.
Names and coordinate facts are curated, not a redistributed source
database. These entries do not contain NASA or ESA images, logos, or
photography from the linked records. Markers retain concise source comments
even when copied out of this checkout.

- Lunar site coordinates use the NASA NSSDCA [Apollo landing
  table](https://nssdc.gsfc.nasa.gov/planetary/lunar/apolloland.html) and the
  NASA [lunar spacecraft table](https://nssdc.gsfc.nasa.gov/planetary/lunar/lunar_artifact_impacts.html),
  referencing the DE421 Mean Earth / Polar Axis frame. Include only verified
  touchdowns. Credit NASA Goddard / NSSDCA and the LROC team where cited.
- Mars landing locations are from NASA Goddard Institute for Space
  Studies' [Mars24 lander table](https://www.giss.nasa.gov/tools/mars24/help/landers.html);
  the page names the mission and localization teams behind these figures.
  Huygens uses the touchdown coordinates in the
  [NASA mission record](https://science.nasa.gov/mission/cassini-huygens/),
  credit NASA/JPL and ESA. Venus positions are the historical coordinates in
  the NASA NSSDCA records for [Venera 13](https://nssdc.gsfc.nasa.gov/imgcat/html/object_page/v13_yg06847.html)
  and [Venera 14](https://nssdc.gsfc.nasa.gov/imgcat/html/object_page/v14_yg06848.html),
  at the precision quoted there. The Russia-sourced images on those pages
  are intentionally not included.
- Landmark facts come from the IAU Working Group for Planetary System
  Nomenclature's USGS-hosted [Gazetteer of Planetary
  Nomenclature](https://planetarynames.wr.usgs.gov/), accessed December 5,
  2026. Its [FAQ](https://planetarynames.wr.usgs.gov/Page/FAQ) identifies the
  Gazetteer as public domain and gives credit guidance. Use the first
  displayed east-positive control-network center from each cited record.
  Mission-site credits and [NASA media-use caveats](https://www.nasa.gov/nasa-brand-center/images-and-media/)
  are separate. This notice confers no new rights on third-party assets or
  production map packages.

Native marker coordinates retain signed north latitude for the global map
and use **east-positive longitude on the Moon and Venus**, **west-positive
longitude on Mars and Titan**, wrapped to [-180, 180). The catalog keeps the
citations as published, including east-positive Mars values and west-positive
Huygens. For example, Olympus Mons (226° E) becomes 134° in the Mars marker
file; Huygens (192.32° W) becomes -167.68° in the Titan file. The generator
does not silently switch between planetocentric and planetographic latitudes.
Inputs retain source latitude conventions and are intended for the renderer's
global texture previews; alternative shapes, body frames, map references or
high-resolution views may require a proper latitude/frame transformation.
See [IAU coordinate conventions](https://planetarynames.wr.usgs.gov/TargetCoordinates).

Maintain the six snapshots by editing the catalog, not the output files.
`python3 scripts/generate-planetary-markers.py` verifies the checked-in
files without touching them; pass `--write` to regenerate from the local
catalog. There is no provider lookup at generation or render time.
