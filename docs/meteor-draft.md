# Meteor overlay preparation

This draft is not connected to `xp`, TotalMarker's scheduled refresh, or an
installed scene. The existing 2.2.2 renderer can draw the pair, but its scene
validator rejects absent arc files. Wait for the coordinated missing-overlay
change before enabling the feature or adding the paths to shipped TOML. Do not
create empty stand-ins.

## Inputs and appearance

The small editing source is
[`scripts/totalmarker/data/meteor-imo-2026.toml`](../scripts/totalmarker/data/meteor-imo-2026.toml).
It records the Geminids' peak radiant and activity days from the
[International Meteor Organization's 2026 calendar, table 5](https://www.imo.net/files/meteor-shower/cal2026.pdf#page=25).
The inclusive activity dates become a half-open UTC interval. Review facts
against the next edition and update the small catalog in a code change each
year; do not silently reuse an older edition or fetch the calendar per frame.
The one-entry draft makes no coverage claim about other showers.

The viewing zone is the intersection of a peak radiant at least 30° above the
horizon and the Sun at least 12° below it, using the
[USNO approximation](https://aa.usno.navy.mil/faq/sun_approx).
A short lavender edge and a label at its westward head show modeled
viewing geometry. They are not meteor tracks, observed activity, rates, or
forecasts for clouds or moonlight.

## Scratch verification

```sh
PYTHONPATH=scripts:. python3 -B -m unittest tests.test_meteor_draft
PYTHONPATH=scripts:. python3 -B -m tests.native_renderer_meteor /absolute/path/to/xplanet2
```

The native check renders finite Lambert frames in a temporary directory using
shipped 2.2.2. It omits the layers entirely in scratch scenes outside active
periods so the check does not depend on a new renderer.

The draft's publisher uses the same journal-before-files pattern as storm
publication, with explicit ownership checks and journaled removal. Two
separate filenames cannot be replaced in a single filesystem operation.
Recover under the same lock before the next cooperating read; recovery will
not replace or delete an unverified file. A failed input is reported as a
failure. It may retain a digest-verified pair only for the same effective
scene time. Inactive or disabled output has neither file.

Production still needs to connect the scene clock and the shared TotalMarker
lock and pending recovery, then exercise first start, refresh, disable, and
selection validation against the exact renderer selected for that release.
