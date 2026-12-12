# Meteor showers

TotalMarker can draw a short lavender edge and a label for a meteor shower
viewing zone on an Earth scene. It shows where the modeled radiant is high
and the Sun is low, not a meteor trail, an observed count, or a local
weather or moonlight forecast. In Xplanet 2.2.4, the shower name uses the
scene’s label size plus its optional `[label].accent_size_offset`. For
example, size 14 with offset 4 draws the name at 18 without enlarging
other labels. All generated meteor shower names use the accent role without
specifying an absolute size. Leave the offset unset for the base size.
For authored marker rows, an explicit numeric `fontsize=` wins even if
`fontrole=accent` appears on the same row. Use the paired
2.2.4 renderer for these generated markers.

1. In your Earth scene, append `"markers/meteor"` to `[layers].markers`
   and `"arcs/meteor"` to `[layers].arcs`. Keep the other entries in
   each list. Use the paired 2.2.4 renderer; absent generated files are
   skipped before the first refresh or when there is no active shower.
2. In `config/totalmarker.toml`, set `[meteor_showers]` and
   `enabled = true`. The default is off.
3. For a live custom Earth scene on macOS, use the normal one-shot desktop
   session. On Plasma Wayland, use the existing foreground desktop loop
   with your project Earth scene. Enabling the feature for the first time
   may require restarting the macOS session. This does not register a new
   job. Reviewed, reactive, and warm macOS sessions and scenes with replay
   cameras do not refresh these files. For a manual render, refresh them
   explicitly with the same UTC:

```sh
./scripts/run-totalmarker meteor --scene-utc 2027-01-04T03:30:00Z
```

Keep the marker and arc references in the scene when the option is off.
Inactive or disabled refreshes remove the generated pair; no placeholders
are needed. A failed refresh retains a verified pair only for the same
scene time. TotalMarker will not overwrite or remove unrelated files at
those paths. If another TotalMarker job holds the lock, the desktop still
renders that frame without the meteor overlay. Meteor recovery only updates
meteor state; a stuck journal does not block other feeds. The read-only
TotalMarker health report flags a pending meteor journal.

## Catalog updates

Source: International Meteor Organization (IMO) – [www.imo.net](https://www.imo.net).
The offline catalog uses a small, reviewed subset of the
[2026](https://www.imo.net/files/meteor-shower/cal2026.pdf#page=25) and
[2027](https://www.imo.net/files/meteor-shower/cal2027.pdf#page=25) editions,
table 5. The peak radiant is held fixed across the activity window.
Xplanet interprets inclusive activity dates as UTC day boundaries and
computes the viewing geometry independently; it is not an IMO forecast or
endorsement.

Review the next calendar edition each year and ship a launcher-only data
update before the first shower that needs it. To extend coverage, review
the new edition and its corrections,
add `scripts/totalmarker/data/meteor-imo-YEAR.toml` with the edition,
credited source, peak radiants, and half-open UTC intervals, and add the
edition to `EDITIONS` and the portable content tests. Include a year-end
turnover test when a shower starts in December and peaks in January.
This is a launcher-only data update. Neither desktop rendering nor a manual
refresh fetches the calendar. A year outside the reviewed editions reports
an inactive overlay and a note in `totalmarker health`, without repeating
a warning at each desktop redraw or replaying an older year's dates.
