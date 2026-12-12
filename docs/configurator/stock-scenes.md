# Stock scenes

## Planetary stock scenes for Xplanet 2

Open **Browse scenes** in the Configurator and choose Earth, Moon, Mars,
Titan, or Venus. The gallery opens an editable draft; it does not modify
the template or select a desktop scene. Choose **Preview** to render it.

| Body | What the stock scene shows |
| --- | --- |
| Earth | September imagery in an orthographic view at fixed UTC. |
| Moon | Apollo and other landing sites; selected craters and maria. |
| Mars | Mission touchdown sites, Olympus Mons, Valles Marineris, Gale, and Jezero. |
| Titan | The Huygens touchdown on the bundled Titan map. |
| Venus | Approximate Venera 13 and 14 touchdowns on the bundled surface map. |

Earth is a 1920×1080 globe. The other previews are 1920×960 flat maps, using the checkout's existing
texture and the same [static planetary marker layers](../planetary-markers.md)
available for authored scenes. The previews fill the night side to keep
the markers visible. They show neither current rover positions nor how
the surface or sky looked at landing time.

Use a v2 renderer with FreeType text (and JPEG for Venus). The gallery
uses the selected renderer's installed `share/xplanet/fonts/FreeMonoBold.ttf`,
or a regular `fonts/FreeMonoBold.ttf` in the checkout when using an
unpackaged binary. If neither is present, supply the font from your own
authorized local resources or choose an installed v2 renderer with the
font. The editor does not download or install any gallery asset.

To open a template directly, use the checkout's asset root:

```sh
./scripts/xplanet.sh config --scene scripts/configurator/samples/scenes/moon-mission-sites.scene.toml \
  --project-root "$PWD" --renderer /absolute/path/to/xplanet2
```

## Optional installed sky examples

The package's Bright Stars and Constellations templates require your own
authorized star catalogue and, for Constellations, sky-arc data. They are
not part of the planetary gallery above. See the installed
`share/xplanet/config/README.md` for copying a template into your project.
