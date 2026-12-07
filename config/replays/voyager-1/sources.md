# Voyager 1 replay inputs

- [NASA Voyager 1 mission chronology](https://science.nasa.gov/mission/voyager/voyager-1/)
  supplies launch, Jupiter, Saturn, and the heliopause date.
- [NASA's Pale Blue Dot chronology](https://science.nasa.gov/mission/voyager/voyager-1s-pale-blue-dot/)
  supplies the photograph time. Playback does not reproduce the spacecraft's camera or image.
- [NASA/JPL Horizons](https://ssd-api.jpl.nasa.gov/doc/horizons.html) supplies
  Voyager 1 target `-31`, center `500@10` (Sun), geometric position vectors
  with ECLIPTIC J2000 orientation, UT times and AU coordinates. The offline TSV
  contains 2,800 normalized samples: five-day cruise cadence, hourly across
  March 3–8, 1979 and November 10–15, 1980, plus chapter samples. Coordinates are
  rounded to ten decimal places in AU; playback linearly interpolates between samples.
  The manifest verifies the exact TSV SHA-256 before opening. The Horizons
  spacecraft header identifies the trajectory as a patched-conic
  reconstruction through 1980, then a 2022 refit of 1981–1992 tracking
  against DE440, propagated forward. It is not a continuous telemetry log.
  The cruise request ran from 1977-09-05 14:00:00 through 2012-08-26 00:00:00
  at five-day spacing; explicit UTC chapter samples complete the endpoint.
  Queries used `TIME_TYPE=UT`, `REF_PLANE=ECLIPTIC`, `OUT_UNITS=AU-D`,
  `VEC_TABLE=2`, and `CSV_FORMAT=YES`.
- JPL has no vector at liftoff; do not extrapolate back from the first sample,
  1977-09-05T14:00:00Z. The opening interval displays chronology without a plotted position.
- The heliopause chapter uses the end of NASA's published UTC date, not
  a claimed exact crossing instant. The mission did not end there.
- This is a geometric atlas. The two charts are projections, not images
  from Voyager. Chapter pace, plot zoom and colors are editorial choices.
  Axis/range circles are guides, not planet orbits or a modeled heliopause.
