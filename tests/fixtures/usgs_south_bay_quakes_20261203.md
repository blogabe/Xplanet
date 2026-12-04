# USGS South Bay catalog replay

USGS FDSN Event API, retrieved December 3, 2026 UTC. Keeps all 30 events from the response but only the GeoJSON and event fields consumed by the parser. Magnitudes remain unrounded. The test removes the M5.01 event by catalog ID.

- [Source query](https://earthquake.usgs.gov/fdsnws/event/1/query?format=geojson&starttime=2026-11-26T22%3A24%3A00&endtime=2026-12-03T22%3A24%3A00&latitude=33.8847&longitude=-118.4109&maxradiuskm=20&minmagnitude=2.5&orderby=time)
- Source response SHA-256: `64b2a8f6d75d9de1505127877a1f765f3ae64eb88539b38baf39df6c9fb42527`
- Fixture SHA-256: `d5fe33fdcc6315f0c7c90dcb04ced00c12ab76f7e9a8682a7fa7e312a15596ca`
