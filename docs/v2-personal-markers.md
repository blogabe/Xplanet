# Private personal markers

Make an optional marker layer from points you provide yourself. The tool
does not search for addresses, infer coordinates, import contacts, or photos,
fetch live locations, or send telemetry. It does not register a provider,
modify setup, schedule anything, or add the generated markers to a scene.
Personal layers are separate from saved public-source TotalMarker receipts.

From a development checkout, compile a local file and choose its destination:

```zsh
PYTHONPATH=scripts python3 -m totalmarker.personal_layer \
  /path/to/private-points.json --output /path/to/scene/layers/personal.markers
```

A minimal input is UTF-8 JSON:

```json
{
  "schema_version": 1,
  "points": [
    {
      "id": "synthetic-pacific",
      "latitude_deg": 19.5,
      "longitude_deg": -118.625,
      "label": "Synthetic Pacific",
      "time_zone": "America/Los_Angeles"
    }
  ]
}
```

- Up to 128 points. IDs are unique lowercase ASCII slugs, and coordinates
  are numeric, with at most one-microdegree precision. Latitude is −90 to 90; longitude
  is −180 to 180, east positive. Bad rows fail the entire conversion.
- Labels must be printable and nonempty, up to 160 UTF-8 bytes. Double
  quotes and backslashes cannot be escaped by the marker parser, so the
  compiler rejects them rather than silently changing a label.
- `time_zone` is optional. Supply `UTC` or an IANA key such as
  `Asia/Kathmandu`. The default marker shows the clock for the **scene
  instant**, not the compiler's computer clock. This needs the renderer's
  FreeType text build and zoneinfo database. Add
  `--at 2026-03-08T10:00:00Z` to freeze local-time text for a specific
  instant; the compiler uses Python's existing IANA data and writes
  ordinary labels, with no renderer-side timezone dependency. Neither
  path downloads time-zone data. Exact labels depend on the installed
  interpretation of IANA rules.
- Input order has no effect on output order. Last good output is untouched
  if validation or rendering of the marker text fails. A successful
  publication replaces the local output atomically with private file
  permissions on Unix. Existing symlinks and overwriting the input are
  refused. This does not grant permission to distribute the file.

To draw it, add the file under `layers.markers` in an authored scene, or
add `marker_file=personal.markers` to the desired body section of a legacy
Earth config (using that config's normal marker search paths). Text rendering
needs an appropriate local font. Keep original and generated private files
out of public commits, shared scene packs, and deployment directories unless
you intentionally want to share those locations.
