# Xplanet v2 layer inventory

Scene authoring, data acquisition, and drawing are separate jobs. TotalMarker
can describe its saved outputs without fetching data, changing files or
opening a renderer. Configurator or a future scene-pack tool can select and
verify those outputs. A renderer can use the resulting local files without
knowing how the data arrived.

Run the offline inventory explicitly from a development checkout:

```zsh
PYTHONPATH=scripts python3 -m totalmarker.layer_inventory \
  --root /absolute/path/to/disposable-xplanet --config config/totalmarker.toml
```

The config is relative to the explicit root. Add `--at UNIX_SECONDS` to
evaluate age at a controlled time in a fixture. This is not historical
lookup; the command always reads the current saved publication. It does not
execute the launcher, acquire the publication lock, replay pending journals,
read credentials, or contact providers. It returns exit 0 on a readable
inventory regardless of individual availability; invalid configuration or
corrupt global state gives exit 2. The inventory goes to stdout only.

## Contract v1

The top-level object has `schema: "xplanet.layer-inventory"`, integer
`version: 1`, a UTC Unix-second `checked_at`, and a `layers` array. Rows
identify the stable layer `id`, its `kind`, and target `body` (currently
`earth`). One layer can have several artifacts, such as storm markers and
arcs or a satellite definition and its TLE companion.

| Layer | Kind | Renderer handoff after selection |
| --- | --- | --- |
| clouds | cloud-map | Cloud texture |
| quake, quake-clusters, volcano | markers | Marker files; clusters include generated sprites |
| storm | marker-arcs | One marker/arc pair |
| norad | satellite-track | Satellite definition with matching TLE companion |
| eclipse | marker-arcs | One marker/arc pair, with independent event phase |
| aurora | aurora-overlay | A verified local overlay, not a composed night map |

`availability` answers **what is saved**: `disabled`, `missing`,
`unreadable`, `unverified`, `updating`, `verified`, `valid-empty`, or
`hidden`. A matching receipt with an explicit zero count gives
`valid-empty`; an absent or zero-byte unverified file never does.
`hidden` for an eclipse means that the producer hid the preserved path,
not that it predicted zero eclipses. An active journal or a changing
receipt makes the row `updating`; the command never recovers it.

`freshness` answers **what the saved timestamps support** independently of
availability. A verified empty layer can go stale. `unknown` is not a fetch
failure and does not mean there were no events. `refresh_outcome` describes
the recorded update attempt, separate from the saved bytes and age.
`retained` distinguishes a verified prior publication kept after a failed
or stale refresh. A partially failed optional quake cluster layer does not
invalidate ordinary quake markers. Its own timestamp is not recorded, so
the inventory does not claim current clusters from a current quake feed.
Eclipse uses `event.phase` and `event.overlay` instead of invented age
limits.

Asset paths are relative to the producer root. Each asset records the
observed SHA-256 and byte count when readable. `verified` means the opened
file's hash matched the producer receipt or the recorded
content-addressed sprite name, not that the renderer was run or the
provider was reached. NORAD icons are `observed`, since their names but
not their hashes are stored by the publisher. Artist/marker dependencies
without receipts are not inferred or certified; for example, custom
quake/volcano/storm icons are not included here. Never treat this list as
a complete redistributable bundle.

Provenance includes source/published UTC times and coverage where recorded.
Provider identifiers are coarse names, not URLs or a guarantee that an
active configuration is the one that produced older bytes. The inventory
does not export URLs, credentials, request headers, or raw error messages.

## Scene consumers

An inventory is discovery, not an authored scene or a frozen asset
manifest. Keep it separate from both. A local caller may select a row,
use the existing Configurator capture/normalization checks where
available, and stage verified contained files beside the scene. Reopen
and hash the bytes at staging time; the live producer can publish again
after inventory. Do not apply an unknown future schema or load an
untrusted path. Preserve pair/companion names and any sprite dependencies
when staging. A future scene uses the staged relative paths, not this
inventory's producer-root paths. A frozen export also needs source rights
and an explicit snapshot time; verified producer bytes are not themselves
permission to redistribute.

These are local producer adapters and a command-line discovery contract.
No Configurator UI, cross-process snapshot lease, provider registry,
aurora renderer compositing, or archive replay is claimed by this slice.

### Render a captured TotalMarker layer

A frozen observation contains the captured marker data and its receipt. It
does not include the color palette or fonts. If the marker file uses colors
from Xplanet's RGB table, include the compatible palette in your local scene
bundle and set `palette = "rgb.txt"` at the top of the authored scene. For
text labels, include the appropriate font under the bundle's `fonts/`.
Refer to the captured marker file with `layers.markers`, validate the scene,
then render it. The renderer does not silently replace a missing named
color or fetch its dependencies. The capture is a snapshot and will not
poll the provider or update itself.
